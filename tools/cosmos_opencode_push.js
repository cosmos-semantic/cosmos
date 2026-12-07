// Cosmos plugin for OpenCode. `cosmos setup` installs this file in OpenCode's global plugin folder (cosmos-push.js in
// <config>/plugins); `cosmos setup --remove` removes it. Setup fills in the placeholders __PYTHON__, __PORT__ and __MODE__.
//
// MODE "watchdog" (the default install): delivers the progress watchdog's pending verdicts (WARNING / STUCK) through
// the context hook, and tells the daemon the session is active. It never binds a prompt.
// MODE "push" (cosmos setup --with-push): also binds the user's latest message when it changes, and injects the
// bundle. The bundle is never re-bound on a tool-loop continuation of the same message.
//
// Cosmos automatic context push for OpenCode, verdict delivery included. No npm imports: OpenCode skips a plugin whose
// import cannot be resolved. Only Node built-ins are used. Every call has a time budget; on a timeout or any failure
// nothing is injected, and the model request is never affected.

import { spawn } from "node:child_process"
import { existsSync, readFileSync } from "node:fs"
import { homedir } from "node:os"
import { join } from "node:path"

const PYTHON = __PYTHON__
const PORT = __PORT__
const MODE = __MODE__
const BASE = "http://127.0.0.1:" + PORT
const BIND_TIMEOUT_MS = 6000 // above the daemon's push budget (5 s), so the daemon answers first
const POLL_TIMEOUT_MS = 4000 // a poll can run a checkpoint (about 2-3 s on Windows)
const POLL_EVERY_MS = 15000
const RETRY_AFTER_MS = 5000

let daemonRequested = false
let lastPoll = 0
const bound = new Map() // session id -> { key, text, retryAt }

// Starts the daemon once per OpenCode process (not per call). A daemon that is already running answers at once.
function ensureDaemon() {
  if (daemonRequested) return
  daemonRequested = true
  try {
    const child = spawn(PYTHON, ["-m", "tools.cosmos_watchdog", "ensure", "--port", String(PORT)], {
      stdio: "ignore",
      // Windows: never DETACHED_PROCESS (a detached child with no console makes every console child of the daemon open a
      // window); windowsHide keeps the python process itself hidden (CREATE_NO_WINDOW)
      detached: process.platform !== "win32",
      windowsHide: true,
    })
    child.on("error", () => {})
    child.unref()
  } catch (e) {
    // no daemon: the calls below fail fast and inject nothing
  }
}

// The model identity OpenCode reports for this request, when it reports one. Accepts the string form or the
// {id, providerID} object form; returns null when the harness gave nothing (never a guessed model name).
function modelName(event) {
  const model = event && event.model
  if (!model) return null
  if (typeof model === "string") return model
  const id = model.id || model.modelID || model.modelId || model.name
  if (!id) return null
  const provider = model.providerID || model.providerId || (model.provider && (model.provider.id || model.provider.name))
  return provider && !String(id).startsWith(String(provider)) ? String(provider) + "/" + id : String(id)
}

// The text of the latest user message (OpenCode may wrap a message in quotes when it is run from the command line).
function userText(messages) {
  const list = Array.isArray(messages) ? messages : []
  for (let i = list.length - 1; i >= 0; i--) {
    const message = list[i]
    if (!message || message.role !== "user") continue
    const parts = Array.isArray(message.content) ? message.content : [message.content]
    let text = parts
      .map((part) => (typeof part === "string" ? part : part && part.type === "text" ? part.text : ""))
      .join("\n")
      .trim()
    if (text.length > 1 && text.startsWith('"') && text.endsWith('"')) text = text.slice(1, -1).trim()
    return text
  }
  return ""
}

// Unattended safety: while the owner has run `cosmos pause`, every model request carries a stop order. This is a message to
// the model, not a block on its tools (this plugin API has no tool-call hook): OpenCode is told, not stopped.
function pausedNotice() {
  try {
    const file = join(process.env.COSMOS_SAFETY_HOME || join(homedir(), ".cosmos", "safety"), "pause.json")
    if (!existsSync(file)) return null
    let reason = ""
    try {
      reason = String(JSON.parse(readFileSync(file, "utf8")).reason || "")
    } catch (e) {
      // an unreadable pause file is still a pause
    }
    return (
      "COSMOS IS PAUSED by the owner" + (reason ? " (" + reason + ")" : "") + ". Do not run commands, edit files or start " +
      "sub-agents. Stop, tell the owner what you were about to do, and wait. The owner runs `cosmos resume` to continue."
    )
  } catch (e) {
    return null
  }
}

// One request to the daemon, with a time budget. Resolves to the parsed answer, or null.
async function call(method, path, body, timeoutMs) {
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), timeoutMs)
  try {
    const response = await fetch(BASE + path, {
      method,
      headers: body ? { "content-type": "application/json" } : undefined,
      body: body ? JSON.stringify(body) : undefined,
      signal: controller.signal,
    })
    if (!response.ok) return null
    return await response.json()
  } catch (e) {
    return null
  } finally {
    clearTimeout(timer)
  }
}

export default {
  id: "cosmos-push",
  async setup(ctx) {
    const directory = ctx.location.directory
    ensureDaemon()
    await ctx.session.hook("context", async (event) => {
      const stop = pausedNotice()
      if (stop) event.system.push({ type: "text", text: stop })
      try {
        const sessionID = event.sessionID || "default"
        const now = Date.now()
        let entry = null
        if (MODE === "push") {
          const prompt = userText(event.messages)
          entry = bound.get(sessionID)
          const changed = !entry || entry.key !== prompt
          const retryDue = entry && entry.text === null && entry.retryAt && now >= entry.retryAt
          if (changed || retryDue) {
            // Bind once per message. A timed-out bind is retried once, after RETRY_AFTER_MS, because the daemon keeps
            // the finished binding and answers the retry at once.
            const answer = prompt
              ? await call(
                  "POST",
                  "/cosmos-watchdog/event",
                  { hook_event_name: "UserPromptSubmit", harness: "opencode", model: modelName(event),
                    mode: "push", session_id: sessionID, cwd: directory, prompt },
                  BIND_TIMEOUT_MS,
                )
              : null
            const text = answer && typeof answer.context === "string" ? answer.context : null
            entry = { key: prompt, text, retryAt: text === null && prompt ? Date.now() + RETRY_AFTER_MS : 0 }
            bound.set(sessionID, entry)
          }
        }
        // Watchdog verdicts: asked for at most every POLL_EVERY_MS, not on every call. The same request tells the daemon
        // that this session is active, which is how an OpenCode session gets checkpoints without tool hooks.
        let pending = null
        if (now - lastPoll >= POLL_EVERY_MS) {
          lastPoll = now
          const answer = await call(
            "POST",
            "/cosmos-watchdog/event",
            { hook_event_name: "UserPromptSubmit", harness: "opencode", model: modelName(event), mode: MODE,
              session_id: sessionID, cwd: directory, prompt: "" },
            POLL_TIMEOUT_MS,
          )
          if (answer && typeof answer.context === "string") pending = answer.context
        }
        for (const text of [pending, entry ? entry.text : null]) {
          if (text) event.system.push({ type: "text", text })
        }
      } catch (e) {
        // a binding or watchdog hook degrades; it never breaks the model request
      }
    })
  },
}
