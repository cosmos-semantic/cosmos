/* ============================================================================
   Cosmos Observatory Launcher — splash orchestration
   ----------------------------------------------------------------------------
   Polls /api/health (preferred) or /api/worlds on the same origin (the
   Observatory's own HTTP server). As soon as the JSON shape looks like the
   Observatory, we fade the splash out and reveal the iframe. After 25 seconds
   without success we surface the error card with whatever the log endpoint
   returned (or a small "no log available" message).
   ============================================================================ */

(function () {
  "use strict";

  const TIMEOUT_MS = 25_000;
  const POLL_MS = 400;

  const $ = (sel) => document.querySelector(sel);
  const splash = $("#splash");
  const error_ = $("#error");
  const iframe = $("#observatory");
  const phaseTitle = $("#phaseTitle");
  const phaseDetail = $("#phaseDetail");
  const portBadge = $("#portBadge");
  const errorMessage = $("#errorMessage");
  const errorLog = $("#errorLog");
  const retryBtn = $("#retryBtn");
  const openBrowserBtn = $("#openBrowserBtn");
  const checklist = document.querySelectorAll(".checklist li");

  const params = new URLSearchParams(location.search);
  const port = params.get("port") || (location.port || "");
  portBadge.textContent = "port · " + (port || "default");

  // ---------- starfield (subtle, additive) ----------
  const canvas = document.getElementById("sky");
  const ctx = canvas.getContext("2d", { alpha: true });
  let stars = [];
  function fit() {
    canvas.width = window.innerWidth * devicePixelRatio;
    canvas.height = window.innerHeight * devicePixelRatio;
    canvas.style.width = window.innerWidth + "px";
    canvas.style.height = window.innerHeight + "px";
    const target = Math.floor((window.innerWidth * window.innerHeight) / 7000);
    stars = new Array(target).fill(0).map(() => ({
      x: Math.random() * canvas.width,
      y: Math.random() * canvas.height,
      r: Math.random() * 1.2 * devicePixelRatio,
      a: 0.2 + Math.random() * 0.6,
      v: 0.0008 + Math.random() * 0.0015,
    }));
  }
  fit();
  window.addEventListener("resize", fit);
  function draw(t) {
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    for (const s of stars) {
      s.a += Math.sin(t * s.v + s.x) * 0.004;
      const a = Math.max(0.05, Math.min(0.95, s.a));
      ctx.beginPath();
      ctx.fillStyle = "rgba(200,220,255," + a.toFixed(3) + ")";
      ctx.arc(s.x, s.y, s.r, 0, Math.PI * 2);
      ctx.fill();
    }
    requestAnimationFrame(draw);
  }
  requestAnimationFrame(draw);

  // ---------- progress checklist helpers ----------
  function setStep(name, done) {
    const li = document.querySelector('[data-step="' + name + '"]');
    if (!li) return;
    li.classList.toggle("done", !!done);
  }

  // ---------- health probe ----------
  let cancelled = false;
  let startTime = Date.now();
  let attempts = 0;

  const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  async function probe() {
    attempts += 1;
    phaseTitle.textContent = "Booting Observatory";
    phaseDetail.textContent = "Connecting to 127.0.0.1:" + (port || "default") + "…";

    let res;
    try {
      res = await fetch("/api/status", { cache: "no-store" });
    } catch (_e) {
      res = null;
    }

    if (res && res.ok) {
      setStep("server", true);
      phaseTitle.textContent = "Configuring worlds";
      phaseDetail.textContent = "Attaching Cosmos worlds…";
      await wait(450);

      setStep("worlds", true);
      phaseTitle.textContent = "Indexing semantic graph";
      phaseDetail.textContent = "Reading nodes, edges, and authority rules…";

      try {
        const g = await fetch("/api/graph?world=all", { cache: "no-store" });
        if (g.ok) {
          const gd = await g.json();
          const n = (gd.nodes || []).length;
          const e = (gd.edges || []).length;
          setStep("graph", true);
          phaseTitle.textContent = "Universe ready";
          phaseDetail.textContent = "Loaded " + n + " nodes · " + e + " edges";
        }
      } catch (_e2) {
        setStep("graph", true);
      }

      await wait(550);
      reveal();
      return true;
    }
    return false;
  }

  async function loop() {
    while (!cancelled && Date.now() - startTime < TIMEOUT_MS) {
      const ok = await probe();
      if (ok) return;
      await new Promise((r) => setTimeout(r, POLL_MS));
    }
    if (!cancelled) showError("Observatory did not respond within 25 seconds.");
  }

  function reveal() {
    splash.classList.add("fade-out");
    iframe.classList.add("ready");
    setTimeout(() => splash.classList.add("hidden"), 700);
  }

  async function showError(message) {
    splash.classList.add("hidden");
    error_.classList.remove("hidden");
    errorMessage.textContent = message;
    try {
      const r = await fetch("/api/diagnostics", { cache: "no-store" });
      if (r.ok) {
        const j = await r.json();
        errorLog.textContent = JSON.stringify(j, null, 2);
      } else {
        errorLog.textContent = "GET /api/diagnostics → " + r.status;
      }
    } catch (e) {
      errorLog.textContent = "No diagnostics endpoint available.\n" + (e && e.message ? e.message : String(e));
    }
  }

  retryBtn.addEventListener("click", () => {
    error_.classList.add("hidden");
    splash.classList.remove("hidden", "fade-out");
    setStep("server", false);
    setStep("worlds", false);
    setStep("graph", false);
    startTime = Date.now();
    attempts = 0;
    loop();
  });
  openBrowserBtn.addEventListener("click", () => {
    // Same origin — just open in a new tab. Useful when the WebView is wedged.
    window.open(location.origin + "/index.html", "_blank", "noopener");
  });

  loop();
})();
