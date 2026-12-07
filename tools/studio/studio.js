/**
 * Cosmos Studio - Receipts & Audit Console (X-163).
 *
 * The pure rendering and redaction helpers below are exported so the Node
 * regression test exercises exactly the functions the browser runs. Nothing
 * touches the DOM at module scope: importing this file in Node is safe, and
 * `init()` only runs when a document exists.
 *
 * The server already scrubs the ledger. This client applies a second, final
 * pass and renders every value as text, never as markup. No external chart
 * library, font, icon pack or network call is used.
 */

const KIND_LABELS = {
  "contract.created": "Contract created",
  "contract.updated": "Contract updated",
  "contract.verified": "Contract verified",
  "guard.blocked": "Guard blocked",
  "guard.detected": "Guard detected",
  "context.bound": "Context bound",
  "harness.switched": "Harness switched",
  "model.switched": "Model switched",
};

const VIEW_TITLES = {
  overview: "Overview",
  receipts: "Receipts",
  "guard-blocks": "Guard Blocks",
  contracts: "Contracts",
  models: "Models",
};

const THEME_KEY = "cosmos.studio.theme";
const RAIL_KEY = "cosmos.studio.rail";

/* -- text safety ---------------------------------------------------- */

export function escapeHtml(value) {
  return String(value == null ? "" : value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

export function humanize(key) {
  return String(key == null ? "" : key)
    .replace(/[_-]+/g, " ")
    .replace(/\b\w/g, (letter) => letter.toUpperCase());
}

/**
 * Final client-side scrub for anything the server did not catch: bearer
 * values, named secrets, provider token shapes, home paths and e-mail
 * addresses. The markers are stable so the Node regression test can assert
 * them.
 */
export function sanitizeReceiptText(value) {
  if (value === null || value === undefined) return "";
  return String(value)
    .replace(/\bBearer\s+[A-Za-z0-9._~+/=-]+/gi, "[redacted-credential]")
    .replace(
      /\b([A-Za-z0-9_.-]*(?:api[_-]?key|token|secret|password|passwd|access[_-]?key))\s*[:=]\s*("[^"]*"|'[^']*'|[^\s,;)}\]]+)/gi,
      (_match, name) => `${name}=[redacted-credential]`,
    )
    .replace(
      /\b(?:sk-[A-Za-z0-9_-]{8,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{10,})\b/g,
      "[redacted-credential]",
    )
    .replace(
      /(?:[A-Za-z]:[\\/]+Users[\\/]+[^\\/\s"'<>|]+|\/Users\/[^/\s"'<>|]+|\/home\/[^/\s"'<>|]+)/gi,
      "[home]",
    )
    .replace(/\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b/gi, "[email]");
}

function highlightRedactions(escaped) {
  return String(escaped).replace(
    /\[REDACTED(?:_EMAIL)?\]|\[redacted-credential\]|\[email\]|\[home\]/gi,
    (marker) => `<span class="chip-redacted">${marker}</span>`,
  );
}

export function formatTime(value) {
  if (!value) return "-";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return sanitizeReceiptText(String(value));
  return date.toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

function rulesFor(row) {
  if (row && Array.isArray(row.rules)) return row.rules.map(String);
  const details = row && row.details;
  if (details && Array.isArray(details.rules)) return details.rules.map(String);
  const findings = details && Array.isArray(details.findings) ? details.findings : [];
  const rules = [];
  for (const finding of findings) {
    if (!finding || typeof finding !== "object") continue;
    const rule = finding.rule_id || finding.rule;
    if (rule && !rules.includes(String(rule))) rules.push(String(rule));
  }
  return rules;
}

function reasonFor(row) {
  const details = row && row.details;
  const findings = details && Array.isArray(details.findings) ? details.findings : [];
  for (const finding of findings) {
    if (finding && typeof finding === "object" && finding.reason) {
      return sanitizeReceiptText(String(finding.reason));
    }
  }
  return "";
}

function kindClass(kind) {
  const head = String(kind || "").split(".")[0].replace(/[^a-z0-9_-]/gi, "");
  return head || "receipt";
}

function identityFor(row) {
  const harness = row && row.harness ? sanitizeReceiptText(row.harness) : "unattributed";
  const model = row && row.model ? sanitizeReceiptText(row.model) : "";
  return model ? `${harness} / ${model}` : harness;
}

function verdictFor(row) {
  const details = row && row.details;
  const verdict = details && details.verdict ? String(details.verdict).toUpperCase() : "";
  return verdict;
}

/* -- pure renderers ------------------------------------------------- */

function kindBadge(kind) {
  const safeKind = sanitizeReceiptText(kind || "receipt");
  const label = KIND_LABELS[safeKind] || humanize(safeKind);
  return `<span class="kind-badge kind-${escapeHtml(kindClass(safeKind))}">${escapeHtml(label)}</span>`;
}

export function renderTimeline(receipts) {
  if (!Array.isArray(receipts) || receipts.length === 0) return "";
  return receipts.map((row, index) => {
    const kind = sanitizeReceiptText(row && row.kind ? row.kind : "receipt");
    const summary = escapeHtml(
      sanitizeReceiptText(row && row.summary ? row.summary : "No summary recorded."),
    );
    const at = escapeHtml(formatTime(row && row.at));
    const identity = escapeHtml(identityFor(row));
    const chips = rulesFor(row)
      .map((rule) => `<span class="rule-chip">${escapeHtml(sanitizeReceiptText(rule))}</span>`)
      .join("");
    return `<li class="timeline-item" data-index="${index}" tabindex="0" role="button">` +
      `<span class="timeline-dot kind-${escapeHtml(kindClass(kind))}" aria-hidden="true"></span>` +
      `<span class="timeline-main"><span class="timeline-kind">${escapeHtml(kind)}</span>` +
      `<span class="timeline-summary">${summary}</span></span>` +
      `<span class="timeline-meta"><span>${at}</span><span>${identity}</span>${chips}</span>` +
      `</li>`;
  }).join("");
}

export function renderReceiptRows(rows) {
  if (!Array.isArray(rows) || rows.length === 0) return "";
  return rows.map((row, index) => {
    const reason = reasonFor(row);
    const summary = sanitizeReceiptText(row && row.summary ? row.summary : "No summary recorded.");
    const rules = rulesFor(row);
    const contract = row && row.contract_id ? sanitizeReceiptText(row.contract_id) : "";
    const ruleHtml = rules
      .map((rule) => `<span class="rule-chip">${escapeHtml(sanitizeReceiptText(rule))}</span>`)
      .join("");
    const contractHtml = contract
      ? `<span class="contract-chip" title="${escapeHtml(contract)}">${escapeHtml(contract)}</span>`
      : "";
    return `<tr class="receipt-row" data-index="${index}" tabindex="0">` +
      `<td class="time-cell">${escapeHtml(formatTime(row && row.at))}</td>` +
      `<td>${kindBadge(row && row.kind)}</td>` +
      `<td class="summary-cell">` +
      (reason ? `<span class="summary-reason">${escapeHtml(reason)}</span>` : "") +
      `<span class="summary-text">${escapeHtml(summary)}</span></td>` +
      `<td><div class="rule-chips">${ruleHtml}${contractHtml}</div></td>` +
      `<td class="identity">${escapeHtml(identityFor(row))}</td>` +
      `</tr>`;
  }).join("");
}

export function renderHarnessModelTable(rows) {
  if (!Array.isArray(rows) || rows.length === 0) return "";
  return rows.map((row) => {
    const detected = Number(row.guard_detected || 0);
    const blocked = Number(row.guard_blocked || 0);
    const guardTotal = detected + blocked;
    const passed = Number(row.verifications_passed || 0);
    const failed = Number(row.verifications_failed || 0);
    const blockRate = guardTotal ? `${Math.round((blocked / guardTotal) * 100)}%` : "-";
    const harness = escapeHtml(sanitizeReceiptText(row.harness || "unattributed"));
    const model = escapeHtml(sanitizeReceiptText(row.model || "unattributed"));
    return `<tr><td>${harness}</td><td>${model}</td>` +
      `<td class="num">${Number(row.events || 0)}</td>` +
      `<td class="num">${blocked}</td>` +
      `<td>${passed} pass / ${failed} fail</td>` +
      `<td class="num">${blockRate}</td></tr>`;
  }).join("");
}

export function renderModelTable(rows) {
  if (!Array.isArray(rows) || rows.length === 0) return "";
  return rows.map((row) => {
    const detected = Number(row.guard_detected || 0);
    const blocked = Number(row.guard_blocked || 0);
    const guardTotal = detected + blocked;
    const passed = Number(row.verifications_passed || 0);
    const failed = Number(row.verifications_failed || 0);
    const verifyTotal = passed + failed;
    const blockRate = guardTotal ? `${Math.round((blocked / guardTotal) * 100)}%` : "-";
    const verifyRate = verifyTotal ? `${Math.round((passed / verifyTotal) * 100)}%` : "-";
    const rules = Array.isArray(row.top_blocked_rules) && row.top_blocked_rules.length
      ? row.top_blocked_rules
        .map((rule) => `${sanitizeReceiptText(rule.rule)} (${Number(rule.count || 0)})`)
        .join(", ")
      : "-";
    const harness = escapeHtml(sanitizeReceiptText(row.harness || "unattributed"));
    const model = escapeHtml(sanitizeReceiptText(row.model || "unattributed"));
    return `<tr><td>${harness}</td><td>${model}</td>` +
      `<td class="num">${Number(row.events || 0)}</td>` +
      `<td class="num">${Number(row.context_binds || 0)}</td>` +
      `<td class="num">${blocked}</td>` +
      `<td class="num">${blockRate}</td>` +
      `<td class="num">${verifyRate}</td>` +
      `<td>${escapeHtml(rules)}</td></tr>`;
  }).join("");
}

export function renderActivitySeries(series) {
  if (!Array.isArray(series) || series.length === 0) {
    return '<p class="empty">No activity in this window.</p>';
  }
  const values = series.map((bucket) => [
    Number(bucket.blocked || 0),
    Number(bucket.context_bound || 0),
    Number(bucket.detected || 0),
    Number(bucket.verified || 0),
    Number(bucket.total || 0),
  ]);
  const max = Math.max(1, ...values.flat());
  const height = (value) => {
    const count = Number(value || 0);
    if (count <= 0) return "0%";
    return `${Math.max(3, Math.round((count / max) * 100))}%`;
  };
  return series.map((bucket) => {
    const blocked = Number(bucket.blocked || 0);
    const bound = Number(bucket.context_bound || 0);
    const detected = Number(bucket.detected || 0);
    const verified = Number(bucket.verified || 0);
    const total = Number(bucket.total || 0);
    const label = sanitizeReceiptText(bucket.label || "");
    const tip = `${label}\nblocked ${blocked} | binds ${bound} | detected ${detected} | ` +
      `verified ${verified} | total ${total}`;
    return `<div class="chart-col" tabindex="0" data-tip="${escapeHtml(tip)}"` +
      ` aria-label="${escapeHtml(tip.replace(/\n/g, ": "))}">` +
      `<div class="chart-bars">` +
      `<span class="bar bar-blocked" style="height:${height(blocked)}"></span>` +
      `<span class="bar bar-bound" style="height:${height(bound)}"></span>` +
      `<span class="bar bar-detected" style="height:${height(detected)}"></span>` +
      `</div><span class="chart-label">${escapeHtml(label)}</span></div>`;
  }).join("");
}

export function renderDetails(value) {
  if (value === null || value === undefined || value === "") {
    return '<span class="muted">-</span>';
  }
  if (Array.isArray(value)) {
    if (value.length === 0) return '<span class="muted">[]</span>';
    return `<ul class="detail-list">${value.map((item) => `<li>${renderDetails(item)}</li>`).join("")}</ul>`;
  }
  if (typeof value === "object") {
    const entries = Object.entries(value);
    if (entries.length === 0) return '<span class="muted">{}</span>';
    return `<dl class="detail-grid">${entries.map(([key, item]) =>
      `<dt>${escapeHtml(humanize(key))}</dt><dd>${renderDetails(item)}</dd>`).join("")}</dl>`;
  }
  return `<span class="detail-scalar">${highlightRedactions(
    escapeHtml(sanitizeReceiptText(String(value))),
  )}</span>`;
}

/* -- browser state -------------------------------------------------- */

const state = {
  view: "overview",
  window: "all",
  kind: "",
  q: "",
  guardQ: "",
  rule: "",
  harness: "",
  report: null,
  page: null,
  guardPage: null,
  verifyPage: null,
  stats: null,
  info: null,
  harnesses: null,
  contracts: null,
  diff: null,
  peekList: "receipts",
  peekIndex: -1,
  requestId: 0,
};

function $(id) {
  return typeof document === "undefined" ? null : document.getElementById(id);
}

function setText(id, value) {
  const element = $(id);
  if (element) element.textContent = value == null ? "" : String(value);
}

function setHidden(id, hidden) {
  const element = $(id);
  if (element) element.hidden = Boolean(hidden);
}

function setKpi(id, value, note) {
  const card = $(id);
  if (!card) return;
  const strong = card.querySelector(".kpi-value");
  if (strong) strong.textContent = String(value);
  const noteElement = card.querySelector(".kpi-note");
  if (noteElement && note != null) noteElement.textContent = String(note);
}

async function getJson(path) {
  const response = await fetch(path, {
    headers: { Accept: "application/json" },
    cache: "no-store",
  });
  if (!response.ok) throw new Error(`${path} answered ${response.status}`);
  return response.json();
}

function listFor(name) {
  if (name === "guard") return state.guardPage && state.guardPage.receipts ? state.guardPage.receipts : [];
  if (name === "verification") {
    return state.verifyPage && state.verifyPage.receipts ? state.verifyPage.receipts : [];
  }
  return state.page && state.page.receipts ? state.page.receipts : [];
}

function windowLabel() {
  return { "24h": "last 24 hours", "7d": "last 7 days", "30d": "last 30 days" }[state.window]
    || "all time";
}

/* -- theme and rail ------------------------------------------------- */

function applyTheme(theme, persist) {
  const next = theme === "light" ? "light" : "dark";
  document.documentElement.setAttribute("data-theme", next);
  const button = $("themeToggle");
  if (button) {
    button.setAttribute("aria-label", next === "light" ? "Switch to dark theme" : "Switch to light theme");
  }
  setText("themeLabel", next === "light" ? "Dark" : "Light");
  if (persist) {
    try { window.localStorage.setItem(THEME_KEY, next); } catch (_error) { /* private mode */ }
  }
}

function toggleTheme() {
  applyTheme(document.documentElement.getAttribute("data-theme") === "light" ? "dark" : "light", true);
}

function toggleRail() {
  const shell = $("studioShell");
  if (!shell) return;
  const collapsed = shell.classList.toggle("rail-collapsed");
  const button = $("railToggle");
  if (button) {
    button.setAttribute("aria-expanded", collapsed ? "false" : "true");
    button.setAttribute("aria-label", collapsed ? "Expand navigation" : "Collapse navigation");
  }
  try { window.localStorage.setItem(RAIL_KEY, collapsed ? "collapsed" : "expanded"); } catch (_error) { /* ignore */ }
}

/* -- navigation ----------------------------------------------------- */

function setView(view) {
  if (!VIEW_TITLES[view]) return;
  state.view = view;
  for (const button of document.querySelectorAll("[data-nav]")) {
    button.classList.toggle("is-active", button.dataset.nav === view);
  }
  for (const section of document.querySelectorAll("[data-view-panel]")) {
    section.classList.toggle("is-active", section.dataset.viewPanel === view);
  }
  setText("viewTitle", VIEW_TITLES[view]);
  if (view === "overview") renderOverview();
  else if (view === "receipts") renderReceipts();
  else if (view === "guard-blocks") renderGuardBlocks();
  else if (view === "contracts") renderContractsView();
  else if (view === "models") renderModels();
  if (typeof window !== "undefined") window.scrollTo({ top: 0, behavior: "smooth" });
}

function syncWindowControl() {
  for (const button of document.querySelectorAll("#windowControl [data-window]")) {
    const active = button.dataset.window === state.window;
    button.classList.toggle("is-active", active);
    button.setAttribute("aria-pressed", active ? "true" : "false");
  }
}

function syncKindFilters() {
  for (const button of document.querySelectorAll("#kindFilters [data-kind]")) {
    button.classList.toggle("is-active", (button.dataset.kind || "") === state.kind);
  }
}

function syncRulePill() {
  const pill = $("rulePill");
  if (!pill) return;
  pill.hidden = !state.rule;
  setText("rulePillText", state.rule || "");
}

function syncHarnessOptions() {
  const select = $("harnessSelect");
  if (!select) return;
  const names = new Set();
  const rows = state.stats && Array.isArray(state.stats.rows) ? state.stats.rows : [];
  for (const row of rows) {
    if (row.harness && row.harness !== "unattributed") names.add(String(row.harness));
  }
  const detected = state.harnesses && Array.isArray(state.harnesses.detected)
    ? state.harnesses.detected : [];
  for (const item of detected) {
    const name = typeof item === "string" ? item : item && item.name;
    if (name) names.add(String(name));
  }
  const sorted = [...names].sort();
  const options = ['<option value="">All harnesses</option>'];
  for (const name of sorted) {
    options.push(`<option value="${escapeHtml(name)}">${escapeHtml(name)}</option>`);
  }
  if (state.harness && !sorted.includes(state.harness)) {
    options.push(`<option value="${escapeHtml(state.harness)}">${escapeHtml(state.harness)}</option>`);
  }
  select.innerHTML = options.join("");
  select.value = state.harness;
}

/* -- header and badges ---------------------------------------------- */

function renderHeader() {
  const info = state.info || {};
  const repo = info.repo_name || info.project_name || "this World";
  setText("repoName", repo);
  const badge = $("repoBadge");
  if (badge) badge.title = info.project_root ? String(info.project_root) : repo;
  setText("repoMeta", info.environment || "read-only");
  setText("repoBreadcrumb", `${repo} / Cosmos Studio`);
  const address = $("liveAddress");
  if (address) {
    address.textContent = typeof location === "undefined" ? "127.0.0.1" : location.host;
    if (typeof location !== "undefined") address.title = `Serving ${location.origin}`;
  }

  const detected = state.harnesses && Array.isArray(state.harnesses.detected)
    ? state.harnesses.detected : [];
  const names = detected
    .map((item) => (typeof item === "string" ? item : item && item.name))
    .filter(Boolean);
  setText("harnessPill", names.length ? `harnesses: ${names.join(", ")}` : "harnesses: none detected");
  const pill = $("harnessPill");
  if (pill) pill.title = names.length ? names.join(", ") : "No local harness detected";
}

function renderBadges() {
  const total = state.report && state.report.totals ? Number(state.report.totals.total || 0) : 0;
  const receipts = state.page ? Number(state.page.total || 0) : 0;
  const blocks = state.guardPage ? Number(state.guardPage.total || 0) : 0;
  const contracts = state.contracts ? Number(state.contracts.count || 0) : 0;
  const models = state.stats && Array.isArray(state.stats.rows) ? state.stats.rows.length : 0;
  setText("badgeOverview", total);
  setText("badgeReceipts", receipts);
  setText("badgeGuardBlocks", blocks);
  setText("badgeContracts", contracts);
  setText("badgeModels", models);
}

/* -- overview ------------------------------------------------------- */

function renderOverview() {
  const report = state.report || {};
  const totals = report.totals || {};
  const blocked = Number(totals["guard.blocked"] || 0);
  const verified = Number(totals["contract.verified"] || 0);
  const binds = Number(totals["context.bound"] || 0);

  const rows = state.stats && Array.isArray(state.stats.rows) ? state.stats.rows : [];
  const events = rows.reduce((sum, row) => sum + Number(row.events || 0), 0);
  const attributed = rows
    .filter((row) => row.harness !== "unattributed" || row.model !== "unattributed")
    .reduce((sum, row) => sum + Number(row.events || 0), 0);
  const coverage = events ? Math.round((attributed / events) * 100) : null;

  setKpi("kpiBlocked", blocked, blocked ? "by the Guard" : "no blocks");
  setKpi("kpiVerifications", verified, verified ? "contract checks" : "no checks");
  setKpi("kpiBinds", binds, binds ? "sessions and turns" : "no binds");
  setKpi("kpiAttribution", coverage === null ? "-" : `${coverage}%`,
    events ? `${attributed}/${events} attributed` : "no receipts yet");

  const series = Array.isArray(report.activity_series) ? report.activity_series : [];
  const chart = $("activityChart");
  if (chart) chart.innerHTML = renderActivitySeries(series);
  const seriesTotal = series.reduce((sum, bucket) => sum + Number(bucket.total || 0), 0);
  setText("chartMeta", `${series.length} buckets | ${seriesTotal} receipts | ${windowLabel()}`);

  renderRecentBlocks();
  renderRuleList();
}

function renderRecentBlocks() {
  const rows = state.guardPage && Array.isArray(state.guardPage.receipts)
    ? state.guardPage.receipts.slice(0, 6) : [];
  const list = $("recentBlocksList");
  if (list) {
    list.innerHTML = rows.map((row, index) => {
      const reason = reasonFor(row) || sanitizeReceiptText(row.summary || "Blocked");
      const summary = sanitizeReceiptText(row.summary || "");
      return `<li data-index="${index}" tabindex="0">` +
        `<span class="block-main"><span class="block-reason">${escapeHtml(reason)}</span>` +
        `<span class="block-summary">${escapeHtml(summary)}</span></span>` +
        `<span class="block-time">${escapeHtml(formatTime(row.at))}</span></li>`;
    }).join("");
  }
  setHidden("recentBlocksEmpty", rows.length > 0);
  const total = state.guardPage ? Number(state.guardPage.total || 0) : 0;
  setText("recentBlocksMeta", `${total} in this window`);
}

function renderRuleList() {
  const rules = (state.report && state.report.blocked_by_rule) || {};
  const entries = Object.entries(rules).sort((a, b) => (Number(b[1]) - Number(a[1]))
    || String(a[0]).localeCompare(String(b[0])));
  const max = entries.reduce((top, entry) => Math.max(top, Number(entry[1] || 0)), 1);
  const list = $("ruleList");
  if (list) {
    list.innerHTML = entries.map(([rule, count]) => {
      const width = Math.max(4, Math.round((Number(count || 0) / max) * 100));
      return `<li data-rule="${escapeHtml(rule)}" tabindex="0">` +
        `<span><span class="rule-name">${escapeHtml(sanitizeReceiptText(rule))}</span>` +
        `<span class="rule-bar"><span style="width:${width}%"></span></span></span>` +
        `<span class="rule-count">${Number(count || 0)}</span></li>`;
    }).join("");
  }
  setHidden("ruleEmpty", entries.length > 0);
  setText("ruleMeta", `${entries.length} rule${entries.length === 1 ? "" : "s"}`);
}

/* -- receipts and guard blocks -------------------------------------- */

function renderReceipts() {
  const page = state.page || { receipts: [], total: 0, returned: 0 };
  const rows = Array.isArray(page.receipts) ? page.receipts : [];
  const body = $("receiptsBody");
  if (body) body.innerHTML = renderReceiptRows(rows);
  setHidden("receiptsEmpty", rows.length > 0);
  setText("receiptCount", `${Number(page.total || rows.length)} receipts | ${rows.length} shown`);
}

function renderGuardBlocks() {
  const page = state.guardPage || { receipts: [], total: 0 };
  const rows = Array.isArray(page.receipts) ? page.receipts : [];
  const body = $("guardBody");
  if (body) body.innerHTML = renderReceiptRows(rows);
  setHidden("guardEmpty", rows.length > 0);
  setText("guardCount", `${Number(page.total || rows.length)} in this window`);
}

/* -- contracts ------------------------------------------------------ */

function renderContractsView() {
  const payload = state.contracts || { contracts: [], count: 0 };
  const contracts = Array.isArray(payload.contracts) ? payload.contracts : [];
  const diff = state.diff || {};
  const files = Array.isArray(diff.files) ? diff.files : [];
  const modified = files.length;
  const outOfScope = Number(diff.totals && diff.totals.out_of_scope || 0);

  const list = $("contractsList");
  if (list) {
    list.innerHTML = contracts.map((contract) => {
      const name = sanitizeReceiptText(contract.task_id || contract.id || "contract");
      const status = sanitizeReceiptText(contract.status || "active");
      const mode = sanitizeReceiptText(contract.mode || "write");
      const paths = Array.isArray(contract.allowed_paths) ? contract.allowed_paths : [];
      const pathHtml = paths.length
        ? paths.map((path) => `<span class="path-chip">${escapeHtml(sanitizeReceiptText(path))}</span>`).join("")
        : '<span class="muted">no paths declared</span>';
      const proof = sanitizeReceiptText(contract.proof_command || "no proof command");
      return `<article class="contract-card">` +
        `<div class="contract-top"><span class="contract-name">${escapeHtml(name)}</span>` +
        `<span class="contract-status">${escapeHtml(status)} / ${escapeHtml(mode)}</span></div>` +
        `<div class="contract-line"><strong>Allowed</strong><span class="path-chips">${pathHtml}</span></div>` +
        `<div class="contract-line"><strong>Proof</strong><span class="detail-scalar">${escapeHtml(proof)}</span></div>` +
        `</article>`;
    }).join("");
  }
  setHidden("contractsEmpty", contracts.length > 0);
  const empty = $("contractsEmpty");
  if (empty && contracts.length === 0) {
    empty.textContent = `No active contract - ${modified} modified file${modified === 1 ? "" : "s"}`;
  }
  setText("contractsMeta", `${contracts.length} active`);
  setText("contractsCommand", contracts.length ? "cosmos packet verify" : "cosmos packet contract");
  setText("diffLine", diff.is_git_repo
    ? `Working tree: ${modified} changed | ${outOfScope} out of scope`
    : "Working tree: not a git repository");

  const page = state.verifyPage || { receipts: [], total: 0 };
  const rows = Array.isArray(page.receipts) ? page.receipts : [];
  const body = $("verificationBody");
  if (body) {
    body.innerHTML = rows.map((row, index) => {
      const verdict = verdictFor(row) || "UNKNOWN";
      const cls = verdict === "PASS" ? "verdict-pass" : (verdict === "FAIL" ? "verdict-fail" : "verdict-other");
      return `<tr data-index="${index}" tabindex="0">` +
        `<td class="time-cell">${escapeHtml(formatTime(row.at))}</td>` +
        `<td><span class="verdict ${cls}">${escapeHtml(verdict)}</span></td>` +
        `<td><span class="contract-chip">${escapeHtml(sanitizeReceiptText(row.contract_id || "-"))}</span></td>` +
        `<td class="identity">${escapeHtml(identityFor(row))}</td></tr>`;
    }).join("");
  }
  setHidden("verificationEmpty", rows.length > 0);
  setText("verificationMeta", `${Number(page.total || rows.length)} checks`);
}

/* -- models --------------------------------------------------------- */

function renderModels() {
  const stats = state.stats || { rows: [], coverage_note: "no events yet" };
  const rows = Array.isArray(stats.rows) ? stats.rows : [];
  const events = rows.reduce((sum, row) => sum + Number(row.events || 0), 0);
  const attributed = rows
    .filter((row) => row.harness !== "unattributed" || row.model !== "unattributed")
    .reduce((sum, row) => sum + Number(row.events || 0), 0);
  const pct = events ? Math.round((attributed / events) * 100) : 0;
  const fill = $("coverageFill");
  if (fill) fill.style.width = `${pct}%`;
  setText("coverageValue", `${pct}%`);
  setText("coverageNote", stats.coverage_note || "no events yet");
  const body = $("modelBody");
  if (body) body.innerHTML = renderModelTable(rows);
  setHidden("modelEmpty", rows.length > 0);
  setText("modelCount", `${rows.length} group${rows.length === 1 ? "" : "s"}`);
}

/* -- peek drawer ---------------------------------------------------- */

function renderPeek() {
  const rows = listFor(state.peekList);
  const row = rows[state.peekIndex];
  if (!row) return;
  const kind = sanitizeReceiptText(row.kind || "receipt");
  setText("peekTitle", sanitizeReceiptText(row.summary || reasonFor(row) || "Receipt"));
  const badge = $("peekKind");
  if (badge) {
    badge.className = `kind-badge kind-${kindClass(kind)}`;
    badge.textContent = KIND_LABELS[kind] || humanize(kind);
  }
  const entries = [
    ["At", formatTime(row.at)],
    ["Kind", kind],
    ["Harness", row.harness || "unattributed"],
    ["Model", row.model || "unattributed"],
    ["Task", row.task_id || "-"],
    ["Contract", row.contract_id || "-"],
    ["Session", row.session_id || "-"],
    ["Event", row.event_id || "-"],
  ];
  const meta = $("peekMeta");
  if (meta) {
    meta.innerHTML = entries.map(([key, value]) =>
      `<dt>${escapeHtml(key)}</dt><dd>${escapeHtml(sanitizeReceiptText(String(value)))}</dd>`).join("");
  }
  const reason = reasonFor(row);
  const callout = $("peekReason");
  if (callout) {
    callout.hidden = !reason;
    callout.classList.toggle("is-blocked", Boolean(reason) && kind === "guard.blocked");
    callout.innerHTML = reason
      ? `<strong>Plain-English reason</strong>${highlightRedactions(escapeHtml(reason))}`
      : "";
  }
  const details = $("peekDetails");
  if (details) details.innerHTML = renderDetails(row.details || {});
  const raw = $("peekJson");
  let json = "";
  try {
    json = sanitizeReceiptText(JSON.stringify(row, null, 2));
  } catch (_error) {
    json = "{}";
  }
  if (raw) raw.textContent = json;
  setText("peekPosition", `${state.peekIndex + 1} / ${rows.length}`);
}

function openPeek(listName, index) {
  const rows = listFor(listName);
  if (!rows[index]) return;
  state.peekList = listName;
  state.peekIndex = index;
  renderPeek();
  const drawer = $("peekDrawer");
  const backdrop = $("peekBackdrop");
  if (drawer) {
    drawer.classList.add("is-open");
    drawer.setAttribute("aria-hidden", "false");
  }
  if (backdrop) backdrop.hidden = false;
  document.body.classList.add("peek-open");
  const close = $("peekClose");
  if (close) close.focus();
}

function closePeek() {
  const drawer = $("peekDrawer");
  const backdrop = $("peekBackdrop");
  if (drawer) {
    drawer.classList.remove("is-open");
    drawer.setAttribute("aria-hidden", "true");
  }
  if (backdrop) backdrop.hidden = true;
  document.body.classList.remove("peek-open");
  state.peekIndex = -1;
}

function movePeek(delta) {
  const rows = listFor(state.peekList);
  if (!rows.length || state.peekIndex < 0) return;
  const next = Math.max(0, Math.min(rows.length - 1, state.peekIndex + delta));
  state.peekIndex = next;
  renderPeek();
}

function setPeekTab(tab) {
  const formatted = $("peekFormatted");
  const raw = $("peekRaw");
  if (formatted) formatted.hidden = tab !== "formatted";
  if (raw) raw.hidden = tab !== "raw";
  for (const button of document.querySelectorAll(".peek-tab")) {
    const active = button.dataset.tab === tab;
    button.classList.toggle("is-active", active);
    button.setAttribute("aria-selected", active ? "true" : "false");
  }
}

/* -- copy and toast ------------------------------------------------- */

let toastTimer = null;

function showToast(message) {
  const toast = $("toast");
  if (!toast) return;
  toast.textContent = message;
  toast.hidden = false;
  if (toastTimer !== null) clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { toast.hidden = true; }, 1800);
}

async function copyText(text, label) {
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(text);
    } else {
      const area = document.createElement("textarea");
      area.value = text;
      document.body.appendChild(area);
      area.select();
      document.execCommand("copy");
      area.remove();
    }
    showToast(`${label} copied`);
  } catch (_error) {
    showToast("Copy failed");
  }
}

/* -- data refresh --------------------------------------------------- */

function renderAll() {
  renderHeader();
  renderBadges();
  syncWindowControl();
  syncKindFilters();
  syncRulePill();
  syncHarnessOptions();
  renderOverview();
  renderReceipts();
  renderGuardBlocks();
  renderContractsView();
  renderModels();
}

export async function refreshAll() {
  const requestId = ++state.requestId;
  const since = state.window || "all";
  const reportParams = new URLSearchParams({ since, limit: "10" });
  if (state.harness) reportParams.set("harness", state.harness);
  const receiptParams = new URLSearchParams({ since, limit: "200" });
  if (state.kind) receiptParams.set("kind", state.kind);
  if (state.q) receiptParams.set("q", state.q);
  if (state.rule) receiptParams.set("rule_id", state.rule);
  if (state.harness) receiptParams.set("harness", state.harness);
  const guardParams = new URLSearchParams({ since, kind: "guard.blocked", limit: "200" });
  if (state.guardQ) guardParams.set("q", state.guardQ);
  if (state.harness) guardParams.set("harness", state.harness);
  const verifyParams = new URLSearchParams({ since, kind: "contract.verified", limit: "100" });
  if (state.harness) verifyParams.set("harness", state.harness);
  const statsParams = new URLSearchParams({ since });

  const [report, page, guardPage, verifyPage, stats, info, harnesses, contracts, diff] =
    await Promise.all([
      getJson(`/api/cosmos/report?${reportParams.toString()}`),
      getJson(`/api/cosmos/receipts?${receiptParams.toString()}`),
      getJson(`/api/cosmos/receipts?${guardParams.toString()}`),
      getJson(`/api/cosmos/receipts?${verifyParams.toString()}`),
      getJson(`/api/cosmos/model-stats?${statsParams.toString()}`),
      getJson("/api/cosmos/info").catch(() => ({})),
      getJson("/api/cosmos/harnesses").catch(() => ({ detected: [] })),
      getJson("/api/cosmos/contracts").catch(() => ({ contracts: [], count: 0 })),
      getJson("/api/cosmos/diff").catch(() => ({ files: [], totals: {}, is_git_repo: false })),
    ]);
  if (requestId !== state.requestId) return null;

  state.report = report;
  state.page = page;
  state.guardPage = guardPage;
  state.verifyPage = verifyPage;
  state.stats = stats;
  state.info = info;
  state.harnesses = harnesses;
  state.contracts = contracts;
  state.diff = diff;
  renderAll();
  return { report, page, guardPage, verifyPage, stats };
}

function showError(error) {
  showToast(`Could not load receipts: ${error && error.message ? error.message : error}`);
  setText("chartMeta", "load failed");
}

function debounce(callback, delay) {
  let handle = null;
  return (...args) => {
    if (handle !== null) clearTimeout(handle);
    handle = setTimeout(() => callback(...args), delay);
  };
}

/* -- events and boot ------------------------------------------------ */

function bindRowActivation(elementId, listName) {
  const body = $(elementId);
  if (!body) return;
  const choose = (event) => {
    const row = event.target.closest("tr[data-index]");
    if (!row) return;
    openPeek(listName, Number(row.dataset.index));
  };
  body.addEventListener("click", choose);
  body.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" && event.key !== " ") return;
    event.preventDefault();
    choose(event);
  });
}

function bindListActivation(elementId, listName) {
  const list = $(elementId);
  if (!list) return;
  const choose = (event) => {
    const row = event.target.closest("li[data-index]");
    if (!row) return;
    openPeek(listName, Number(row.dataset.index));
  };
  list.addEventListener("click", choose);
  list.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" && event.key !== " ") return;
    event.preventDefault();
    choose(event);
  });
}

function init() {
  const shell = $("studioShell");
  const html = document.documentElement;
  if (shell && html.classList.contains("rail-collapsed-boot")) {
    shell.classList.add("rail-collapsed");
    html.classList.remove("rail-collapsed-boot");
  }
  applyTheme(html.getAttribute("data-theme") || "dark", false);

  const railToggle = $("railToggle");
  if (railToggle) railToggle.addEventListener("click", toggleRail);
  const themeToggle = $("themeToggle");
  if (themeToggle) themeToggle.addEventListener("click", toggleTheme);
  const refresh = $("refreshBtn");
  if (refresh) refresh.addEventListener("click", () => refreshAll().catch(showError));

  for (const button of document.querySelectorAll("[data-nav]")) {
    button.addEventListener("click", () => setView(button.dataset.nav));
  }

  const windowControl = $("windowControl");
  if (windowControl) {
    windowControl.addEventListener("click", (event) => {
      const button = event.target.closest("[data-window]");
      if (!button) return;
      state.window = button.dataset.window || "all";
      syncWindowControl();
      refreshAll().catch(showError);
    });
  }

  const kindFilters = $("kindFilters");
  if (kindFilters) {
    kindFilters.addEventListener("click", (event) => {
      const button = event.target.closest("[data-kind]");
      if (!button) return;
      state.kind = button.dataset.kind || "";
      state.rule = "";
      syncKindFilters();
      syncRulePill();
      refreshAll().catch(showError);
    });
  }

  const rulePill = $("rulePill");
  if (rulePill) {
    rulePill.addEventListener("click", () => {
      state.rule = "";
      syncRulePill();
      refreshAll().catch(showError);
    });
  }

  const harnessSelect = $("harnessSelect");
  if (harnessSelect) {
    harnessSelect.addEventListener("change", () => {
      state.harness = harnessSelect.value || "";
      refreshAll().catch(showError);
    });
  }

  const search = $("receiptSearch");
  if (search) {
    search.addEventListener("input", debounce(() => {
      state.q = search.value.trim();
      refreshAll().catch(showError);
    }, 180));
  }
  const guardSearch = $("guardSearch");
  if (guardSearch) {
    guardSearch.addEventListener("input", debounce(() => {
      state.guardQ = guardSearch.value.trim();
      refreshAll().catch(showError);
    }, 180));
  }

  for (const card of document.querySelectorAll("[data-jump]")) {
    card.addEventListener("click", () => {
      const target = card.dataset.jump;
      const kind = card.dataset.kind || "";
      if (kind) {
        state.kind = kind;
        state.rule = "";
        syncKindFilters();
        syncRulePill();
        setView("receipts");
        refreshAll().catch(showError);
      } else {
        setView(target);
      }
    });
  }

  const ruleList = $("ruleList");
  if (ruleList) {
    const choose = (event) => {
      const row = event.target.closest("li[data-rule]");
      if (!row) return;
      state.rule = row.dataset.rule || "";
      state.kind = "";
      syncKindFilters();
      syncRulePill();
      setView("receipts");
      refreshAll().catch(showError);
    };
    ruleList.addEventListener("click", choose);
    ruleList.addEventListener("keydown", (event) => {
      if (event.key !== "Enter" && event.key !== " ") return;
      event.preventDefault();
      choose(event);
    });
  }

  bindListActivation("recentBlocksList", "guard");
  bindRowActivation("receiptsBody", "receipts");
  bindRowActivation("guardBody", "guard");
  bindRowActivation("verificationBody", "verification");

  const peekClose = $("peekClose");
  if (peekClose) peekClose.addEventListener("click", closePeek);
  const backdrop = $("peekBackdrop");
  if (backdrop) backdrop.addEventListener("click", closePeek);
  for (const tab of document.querySelectorAll(".peek-tab")) {
    tab.addEventListener("click", () => setPeekTab(tab.dataset.tab));
  }
  const copyJson = $("copyJson");
  if (copyJson) {
    copyJson.addEventListener("click", () => {
      const rows = listFor(state.peekList);
      const row = rows[state.peekIndex];
      if (!row) return;
      let text = "{}";
      try { text = JSON.stringify(row, null, 2); } catch (_error) { /* keep {} */ }
      copyText(text, "JSON");
    });
  }
  for (const button of document.querySelectorAll(".copy-prompt")) {
    button.addEventListener("click", () => {
      const code = button.parentElement && button.parentElement.querySelector("code");
      copyText(code ? code.textContent : "", "Prompt");
    });
  }

  document.addEventListener("keydown", (event) => {
    const target = event.target;
    const typing = target && /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName || "");
    if (event.key === "Escape") {
      closePeek();
      return;
    }
    if (typing) return;
    if (event.key === "[") {
      event.preventDefault();
      toggleRail();
      return;
    }
    if (state.peekIndex < 0) return;
    if (event.key === "j" || event.key === "J") {
      event.preventDefault();
      movePeek(1);
    } else if (event.key === "k" || event.key === "K") {
      event.preventDefault();
      movePeek(-1);
    }
  });

  refreshAll().catch(showError);
}

if (typeof window !== "undefined") {
  window.CosmosStudio = {
    refreshAll,
    sanitizeReceiptText,
    renderTimeline,
    renderReceiptRows,
    renderHarnessModelTable,
    renderModelTable,
    renderActivitySeries,
    renderDetails,
    state,
  };
  if (typeof document !== "undefined") {
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", init);
    } else {
      init();
    }
  }
}
