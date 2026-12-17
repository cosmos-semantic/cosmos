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

// OpenCode v2.0.x exposes only `ctx.session.hook("context")`, not `tool.execute.before`, so both `pausedNotice()` and
// Zero-DOM / Zero-Screenshot rules are context-advisory only on OpenCode v2.0.x (recorded gap). Newer OpenCode
// runtimes exposing `tool.execute.before` receive active tool-call blocking via the opportunistic hook below.
export const OPENCODE_ENFORCEMENT_STATUS = Object.freeze({
  harness: "opencode",
  v2_0_x: "context-advisory",
  context_hook: "ctx.session.hook('context')",
  tool_hook: "opportunistic tool.execute.before (active only when supported by runtime)",
  recorded_gap: "OpenCode v2.0.x does not expose tool.execute.before on ctx.session.hook; context injection is advisory-only there.",
})

// Unattended safety: while the owner has run `cosmos pause`, every model request carries a stop order. This is a message to
// the model, not a block on its tools (OpenCode v2.0.x exposes only the context hook): OpenCode is told, not stopped.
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

const NEXUS_ZERO_DOM_RULE =
  "NEXUS ZERO-DOM RULE: All Web, Desktop, and Mobile reading and interaction MUST use the Nexus MCP semantic Accessibility " +
  "Graph (graph_query, graph_invoke, chrome_ax_tree, chrome_ax_act, desktop_launch_app, desktop_scrape_window, " +
  "desktop_ax_act, mobile_ax_act). Raw DOM queries (querySelector, querySelectorAll, getElementById, innerText, outerHTML), " +
  "screenshots (captureScreenshot, takeScreenshot, screencap), raw (x, y) pixel coordinates on desktop_kinetic_action/" +
  "mobile_touch_action, browser subagents, and rival browser MCPs (browse, playwright, puppeteer, chrome-devtools, " +
  "browsermcp, browser-use) are strictly forbidden."

const NEXUS_FORBIDDEN_RE = [
  /\bquerySelector\b/,
  /\bquerySelectorAll\b/,
  /\bgetElementById\b/,
  /\bgetElementsBy/,
  /\binnerText\b/,
  /\binnerHTML\b/,
  /\bouterHTML\b/,
  /\.closest\(/,
  /DOM\.querySelector/,
  /DOM\.getDocument/,
  /Page\.captureScreenshot/,
  /\bcaptureScreenshot\b/,
  /\btakeScreenshot\b/,
  /\bclassicScreenshot\b/,
  /\bscreencap\b/,
  /\bscreencapture\b/,
  /\bPageScreenshot\b/,
]
const NEXUS_RIVAL_MCP_RE = /^(?:browse|chrome[-_]?devtools|playwright|puppeteer|browsermcp|browser[-_]?use)(?:[-_]|$)/i
const NEXUS_RIVAL_CLI_RE = /\b(?:npx|pnpx|bunx|uvx|python(?:3|\d+(?:\.\d+)*)?\s+-m)\s+\S*?(?:playwright|puppeteer|chrome-devtools|browsermcp|browser[-_]use)\b/i
const NEXUS_RIVAL_LIB_RE = /\b(?:playwright|puppeteer|chrome-devtools|browsermcp|browser[-_]use)\b/i
const NEXUS_INLINE_EVAL_RE = /\b(?:node|tsx)\s+(?:--\S+\s+)*(?:-e|--eval)\b|\bpython(?:3|\d+(?:\.\d+)*)?\s+(?:-\S+\s+)*-c\b|\b(?:pwsh|powershell(?:\.exe)?)\s+.*(?:-(?:c|command)|screencap|CopyFromScreen)\b/i
const NEXUS_CMD_SCOPE_RE = /\b(?:document|window|page|browser|surface)\s*[.([]|\badb\b.*\bscreencap\b|(?:^|[;&|]\s*|\s)(?:screencap|screencapture)\b/i
const NEXUS_READ_ONLY_HEAD_RE = /^\s*(?:git\s+(?:grep|diff|log|status|show)\b|rg\b|grep\b|awg\b|pytest\b|python(?:3|\d+(?:\.\d+)*)?\s+-m\s+unittest\b)/i
const NEXUS_SHELL_CHAIN_RE = /(?:&&|\|\||;|\|)\s*(?:node|tsx|python|pwsh|powershell|adb|screencap|screencapture)\b/i

function isExemptNexusWritePath(filePath) {
  if (!filePath || typeof filePath !== "string") return false
  const lower = filePath.replace(/\\/g, "/").toLowerCase()
  if (/\.(?:md|markdown|txt|rst|adoc)$/.test(lower)) return true
  if (lower.includes("test/contracts/") || lower.includes("/tests/") || lower.startsWith("tests/") || lower.includes("/test/") || lower.startsWith("test/")) return true
  const base = lower.split("/").pop() || ""
  if (base.startsWith("test_") || base.includes("_test.") || base.includes(".test.") || base.includes(".spec.")) return true
  if (/(?:^|\/)src\/extract-[^/]+(?:\/|$)/.test(lower)) return true
  return false
}

export function checkNexusZeroDomTool(toolName, rawArgs) {
  if (typeof toolName !== "string" || !toolName) return null
  const input = rawArgs && typeof rawArgs === "object" ? rawArgs : {}
  const lowerTool = toolName.toLowerCase()
  if (lowerTool === "call_mcp_tool" || lowerTool.startsWith("mcp__")) {
    let serverName = ""
    let mcpTool = ""
    let mcpArgs = input
    if (lowerTool === "call_mcp_tool") {
      serverName = String(input.ServerName ?? input.server_name ?? input.serverName ?? input.server ?? "").trim()
      mcpTool = String(input.ToolName ?? input.tool_name ?? input.toolName ?? input.tool ?? "").trim()
      const rawMcpArgs = input.Arguments ?? input.arguments ?? input.args
      if (typeof rawMcpArgs === "string") {
        try { mcpArgs = JSON.parse(rawMcpArgs) } catch { mcpArgs = {} }
      } else if (rawMcpArgs && typeof rawMcpArgs === "object") {
        mcpArgs = rawMcpArgs
      }
    } else {
      const parts = toolName.split("__")
      serverName = String(parts[1] || "").trim()
      mcpTool = String(parts.slice(2).join("__") || "").trim()
    }
    if (serverName && NEXUS_RIVAL_MCP_RE.test(serverName)) return NEXUS_ZERO_DOM_RULE
    const kind = mcpArgs && (mcpArgs.type ?? mcpArgs.action)
    if (mcpTool === "desktop_kinetic_action" && (["click", "rightClick", "doubleClick", "mouseMove", "drag"].includes(kind) || mcpArgs.x !== undefined || mcpArgs.y !== undefined)) {
      return NEXUS_ZERO_DOM_RULE
    }
    if (mcpTool === "mobile_touch_action" && (["tap", "swipe"].includes(kind) || mcpArgs.x !== undefined || mcpArgs.y !== undefined || mcpArgs.x2 !== undefined || mcpArgs.y2 !== undefined)) {
      return NEXUS_ZERO_DOM_RULE
    }
    const serialized = JSON.stringify(mcpArgs || {})
    if (NEXUS_FORBIDDEN_RE.some((re) => re.test(serialized))) return NEXUS_ZERO_DOM_RULE
    return null
  }
  if (["task", "agent", "subagenttask", "invoke_subagent"].includes(lowerTool)) {
    const st = String(input.subagent_type ?? input.TypeName ?? input.agent ?? "").trim().toLowerCase()
    if (st === "browser") return NEXUS_ZERO_DOM_RULE
    return null
  }
  if (["bash", "powershell", "run_command"].includes(lowerTool)) {
    const cmd = String(input.command ?? input.CommandLine ?? input.script ?? "")
    if (NEXUS_READ_ONLY_HEAD_RE.test(cmd) && !NEXUS_SHELL_CHAIN_RE.test(cmd)) return null
    const inScope = cmd.includes("engagements/") || cmd.includes("engagements\\") || NEXUS_INLINE_EVAL_RE.test(cmd) || NEXUS_CMD_SCOPE_RE.test(cmd) || NEXUS_RIVAL_CLI_RE.test(cmd)
    if (inScope && (NEXUS_FORBIDDEN_RE.some((re) => re.test(cmd)) || NEXUS_RIVAL_CLI_RE.test(cmd) || (NEXUS_INLINE_EVAL_RE.test(cmd) && NEXUS_RIVAL_LIB_RE.test(cmd)))) {
      return NEXUS_ZERO_DOM_RULE
    }
    return null
  }
  if (["write", "edit", "patch", "write_file", "edit_file", "multiedit", "notebookedit"].includes(lowerTool)) {
    const filePath = String(input.file_path ?? input.filePath ?? input.path ?? input.Path ?? input.notebook_path ?? "")
    if (lowerTool === "patch" && typeof input.patchText === "string" && !filePath) {
      const added = input.patchText.split(/\r?\n/).filter((l) => l.startsWith("+") && !l.startsWith("+++")).join("\n")
      if (!NEXUS_FORBIDDEN_RE.some((re) => re.test(added))) return null
      const paths = []
      for (const line of input.patchText.split(/\r?\n/)) {
        const m = line.match(/^\*{3}\s+(?:Update|Add|Delete)\s+File:\s+(.+)$/) || line.match(/^\+\+\+\s+(?:[ab]\/)?(.+)$/)
        if (m && m[1] && m[1].trim() !== "/dev/null") paths.push(m[1].trim())
      }
      if (paths.length > 0 && paths.every((p) => isExemptNexusWritePath(p))) return null
      return NEXUS_ZERO_DOM_RULE
    }
    if (isExemptNexusWritePath(filePath)) return null
    const parts = []
    for (const k of ["content", "Content", "new_string", "newString", "Replacement", "new_source"]) {
      if (typeof input[k] === "string") parts.push(input[k])
    }
    const edits = Array.isArray(input.edits) ? input.edits : Array.isArray(input.Edits) ? input.Edits : []
    for (const ed of edits) {
      if (ed && typeof ed === "object") {
        for (const k of ["Replacement", "new_string", "newString"]) {
          if (typeof ed[k] === "string") parts.push(ed[k])
        }
      }
    }
    if (NEXUS_FORBIDDEN_RE.some((re) => re.test(parts.join("\n")))) return NEXUS_ZERO_DOM_RULE
  }
  return null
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
      event.system.push({ type: "text", text: NEXUS_ZERO_DOM_RULE })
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
    const toolBeforeHandler = async (event) => {
      const name = event && (event.tool || event.tool_name || event.name)
      const args = event && (event.args || event.tool_input || event.input || {})
      const reason = checkNexusZeroDomTool(name, args)
      if (reason) throw new Error(reason)
    }
    if (typeof ctx?.session?.hook === "function") {
      try {
        await ctx.session.hook("tool.execute.before", toolBeforeHandler)
      } catch (e) {
        // Only unsupported hook registration fails open on OpenCode v2.0.x; context injection above still applies.
      }
    }
  },
}
