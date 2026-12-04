// Cosmos Studio Live World Dashboard
// Self-contained: powered only by cosmos_studio_app.py's /api/* endpoints.

(function () {
  const $ = (sel) => document.querySelector(sel);

  async function fetchJson(path) {
    const res = await fetch(path, { credentials: "same-origin" });
    if (!res.ok) throw new Error(`${path} ${res.status}`);
    return res.json();
  }

  function esc(text) {
    const d = document.createElement("div");
    d.textContent = text;
    return d.innerHTML;
  }

  async function loadWorldIdentity() {
    try {
      const data = await fetchJson("/api/cosmos/world-identity");
      $("#worldRoot").textContent = data.project_root || "—";
      $("#worldHash").textContent = data.world_hash ? data.world_hash.slice(0, 12) : "—";
      $("#activeModel").textContent = data.active_model || "—";
      $("#activeHarness").textContent = data.active_harness || "—";
      return data;
    } catch (e) {
      $("#worldRoot").textContent = "error";
      return null;
    }
  }

  async function loadInfo() {
    try {
      const data = await fetchJson("/api/cosmos/info");
      $("#env").textContent = data.environment || "—";
      $("#liveNodes").textContent = data.live_nodes !== undefined ? data.live_nodes : "—";
      $("#edges").textContent = data.edges !== undefined ? data.edges : "—";
      const chip = $("#invariantsChip");
      chip.textContent = data.invariants_verified ? "invariants verified" : "invariants unverified";
      chip.className = data.invariants_verified ? "cosmos-chip" : "cosmos-chip cosmos-chip-bad";

      const dshChip = $("#dshChip");
      const dshUrlEl = $("#dshUrl");
      const dshArea = $("#dshArea");
      const dshFrame = $("#dshFrame");
      const dshRetry = $("#dshRetryBtn");
      const dshAvailable = !!data.dsh_available;
      dshUrlEl.textContent = data.dsh_url || "http://127.0.0.1:3080/";
      if (dshAvailable) {
        dshChip.textContent = "DSH online";
        dshChip.className = "cosmos-chip";
        dshFrame.style.display = "block";
        dshFrame.src = data.dsh_url;
        dshRetry.style.display = "none";
        dshArea.querySelector("p").style.display = "none";
      } else {
        dshChip.textContent = "DSH offline";
        dshChip.className = "cosmos-chip cosmos-chip-offline";
        dshFrame.style.display = "none";
        dshRetry.style.display = "inline-block";
        dshFrame.src = "about:blank";
      }
      return data;
    } catch (e) {
      $("#env").textContent = "error";
      return null;
    }
  }

  async function loadDefensibility() {
    try {
      const data = await fetchJson("/api/cosmos/defensibility");
      const box = $("#defensibility");
      box.innerHTML = renderDefensibility(data);
    } catch (e) {
      $("#defensibility").innerHTML = "<p class='cosmos-note'>Defensibility metrics unavailable.</p>";
    }
  }

  function renderDefensibility(data) {
    if (!data || typeof data !== "object") return "<p class='cosmos-note'>No defensibility data.</p>";
    const lines = [];
    for (const [key, value] of Object.entries(data)) {
      const label = key.replace(/([A-Z])/g, " $1").replace(/^/, (m) => m.toUpperCase());
      lines.push(`<div class="cosmos-metric"><div class="cosmos-metric-label">${esc(label)}</div><div class="cosmos-metric-value">${esc(String(value))}</div></div>`);
    }
    return lines.join("") || "<p class='cosmos-note'>Empty.</p>";
  }

  async function loadSelection() {
    try {
      const data = await fetchJson("/api/cosmos/selection");
      const box = $("#selection");
      box.innerHTML = renderSelection(data);
      const swapBtn = $("#swapBtn");
      swapBtn.disabled = false;
      swapBtn.onclick = async () => {
        const sel = box.querySelector(".cosmos-selected");
        if (!sel) return;
        const model = sel.dataset.model;
        const harness = sel.dataset.harness;
        swapBtn.disabled = true;
        swapBtn.textContent = "Swapping…";
        try {
          const res = await fetch("/api/cosmos/swap", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ model, harness }),
          });
          const out = await res.json();
          const result = $("#swapResult");
          if (out.world_identity_preserved) {
            result.textContent = `Swapped to ${model} / ${harness}. World identity preserved.`;
            result.className = "cosmos-note cosmos-note-ok";
          } else {
            result.textContent = `Swap completed but world identity was NOT preserved: ${esc(JSON.stringify(out))}`;
            result.className = "cosmos-note cosmos-note-bad";
          }
        } catch (e) {
          const result = $("#swapResult");
          result.textContent = "Swap failed: " + esc(String(e));
          result.className = "cosmos-note cosmos-note-bad";
        } finally {
          swapBtn.disabled = false;
          swapBtn.textContent = "Swap model/harness";
        }
      };
    } catch (e) {
      $("#selection").innerHTML = "<p class='cosmos-note'>Model/harness catalog unavailable.</p>";
    }
  }

  function renderSelection(data) {
    if (!data) return "<p class='cosmos-note'>No selection data.</p>";
    const items = Array.isArray(data) ? data : data.items || [];
    if (!items.length) return "<p class='cosmos-note'>No models available.</p>";
    return (
      `<ul class="cosmos-list">` +
      items
        .map(
          (item) =>
            `<li class="cosmos-item" data-model="${esc(String(item.model || item.id || ""))}" data-harness="${esc(String(item.harness || ""))}">
              <strong>${esc(String(item.model || item.id || ""))}</strong>
              <span class="cosmos-item-tag">${esc(String(item.status || ""))}</span>
              <span class="cosmos-item-tag">${esc(String(item.route || ""))}</span>
              <div class="cosmos-item-meta">${esc(String(item.privacy || ""))} &middot; ${esc(String(item.cost || ""))} &middot; ${esc(String(item.latency || ""))}</div>
            </li>`
        )
        .join("") +
      `</ul>` +
      `<p class="cosmos-note">Click a row to select it, then press Swap.</p>`
    );
  }

  document.addEventListener("click", (ev) => {
    const item = ev.target.closest(".cosmos-item");
    if (!item) return;
    document.querySelectorAll(".cosmos-item.cosmos-selected").forEach((el) => el.classList.remove("cosmos-selected"));
    item.classList.add("cosmos-selected");
  });

  async function loadEffectLog() {
    try {
      const data = await fetchJson("/api/cosmos/effect-log");
      const box = $("#effectLog");
      const events = Array.isArray(data) ? data : data.events || [];
      box.innerHTML = renderEffectLog(events);
    } catch (e) {
      $("#effectLog").innerHTML = "<p class='cosmos-note'>Effect log unavailable.</p>";
    }
  }

  function renderEffectLog(events) {
    if (!events.length) {
      return `<div class="cosmos-empty">
        <strong>Effect log is empty.</strong>
        <p class="cosmos-note">No effect or guard events yet. Generate one:</p>
        <ul class="cosmos-list">
          <li>cosmos packet contract --id task-1 --mode worker --allow src/auth.py</li>
          <li>cosmos packet verify --contract .cosmos/contracts/task-1.json</li>
          <li>cosmos status</li>
        </ul>
      </div>`;
    }
    return (
      `<ul class="cosmos-list cosmos-list-compact">` +
      events
        .slice(-20)
        .reverse()
        .map(
          (ev) => `<li><span class="cosmos-mono">${esc(String(ev.time || ev.at || ""))}</span> ${esc(String(ev.action || ev.event || ev.type || "event"))}</li>`
        )
        .join("") +
      `</ul>`
    );
  }

  async function syncDshUrl() {
    await loadInfo();
  }

  async function swapModel(model, harness) {
    const res = await fetch("/api/cosmos/swap", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ model, harness }),
    });
    return res.json();
  }

  async function fetchSelection() {
    return fetchJson("/api/cosmos/selection");
  }

  async function init() {
    await Promise.all([loadWorldIdentity(), loadInfo(), loadDefensibility(), loadSelection(), loadEffectLog()]);
    setInterval(() => {
      loadInfo();
      loadEffectLog();
    }, 5000);
  }

  document.addEventListener("DOMContentLoaded", init);
  $("#refreshBtn").addEventListener("click", init);

  // Expose for overlay modules (backwards-compatible API).
  window.CosmosStudio = { swapModel, syncDshUrl, fetchSelection };
})();
