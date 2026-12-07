"""See the world (F-011): what Cosmos knows about a project, and what it last gave the agent.

``cosmos observe [project]`` prints a plain summary and writes ONE static HTML page, ``.cosmos/observe/index.html``
inside the project, then prints that path. It starts no server and opens no window: the user opens the file when they
want it. It is read-only on the project's knowledge: it never builds or refreshes the retrieval index, never attaches a
project and never writes memory. The only things it writes are the page itself and nothing else.

The page shows:
* the world: id, size, git HEAD, whether it is ready;
* every remembered item with its state (active, superseded, retracted), kind, what it is about, when, who recorded it;
* the retrieval index freshness (built at which commit, stale or not, how many files differ);
* exactly what Cosmos gave the agent for the last ``cosmos_bind``: the task, the items with the reason for each, and the
  count and reasons of what was left out. The MCP server records that bundle with ``record_last_bind`` after each bind.
"""
from __future__ import annotations

import html
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

LAST_BIND_RELATIVE = ".cosmos/last-bind.json"
PAGE_RELATIVE = ".cosmos/observe/index.html"
MAX_ITEMS_KEPT = 40
MAX_TEXT = 600


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _clip(value: Any, limit: int = MAX_TEXT) -> Any:
    if isinstance(value, str) and len(value) > limit:
        return value[: limit - 1] + "…"
    return value


def record_last_bind(root: Path | str, task: str, terms: list[str] | None, payload: dict[str, Any],
                     harness: str | None = None) -> bool:
    """Keep the bundle Cosmos just gave an agent, so a person can see it later. Never raises: a failure to record must
    never fail a bind. Returns whether it was written."""
    try:
        path = Path(root) / LAST_BIND_RELATIVE
        if not (Path(root) / ".cosmos").is_dir():
            return False
        items = []
        for item in (payload.get("items") or [])[:MAX_ITEMS_KEPT]:
            items.append({key: _clip(item.get(key)) for key in
                          ("kind", "statement", "source", "why", "mandatory", "project_wide", "rank", "score")
                          if key in item})
        record = {"schema": "cosmos.last-bind/1", "recorded_at": _now(), "harness": harness,
                  "task": _clip(task, 1000), "terms": list(terms or [])[:30], "status": payload.get("status"),
                  "head": payload.get("head"), "world": payload.get("world"), "items": items,
                  "excluded": payload.get("excluded") or {"count": 0, "reasons": {}},
                  "index": payload.get("index"), "timings": payload.get("timings"),
                  "text": _clip(payload.get("text"), 4000)}
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(path.name + f".{os.getpid()}.tmp")
        temp.write_text(json.dumps(record, indent=2, sort_keys=True, ensure_ascii=False), encoding="utf-8")
        os.replace(temp, path)
        try:
            from tools import cosmos_receipts as receipts

            identity = receipts.resolve_identity(root, {"harness": harness})
            receipts.record_event(
                root, "context.bound",
                summary=f"cosmos_bind context bound: {_clip(task, 120)}",
                harness=identity["harness"], model=identity["model"],
                details={"status": payload.get("status"), "head": payload.get("head"),
                         "items": len(items),
                         "excluded": (payload.get("excluded") or {}).get("count")},
            )
        except Exception:  # noqa: BLE001 - a receipt must never break a bind
            pass
        return True
    except Exception:  # noqa: BLE001 - recording is best effort and must not break a bind
        return False


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def collect(root: Path | str) -> dict[str, Any]:
    """Everything the page shows, as plain data (also what ``cosmos observe --json`` prints)."""
    root = Path(root).resolve()
    from tools import cosmos_memory
    out: dict[str, Any] = {"schema": "cosmos.observe/1", "generated_at": _now(), "project": str(root),
                           "project_name": root.name}

    # The world.
    world: dict[str, Any] = {"ready": False}
    manifest = _read_json(root / "cosmos.environment.json")
    if isinstance(manifest, dict):
        world["id"] = manifest.get("environment_id")
    graph = _read_json(root / ".cosmos" / "graph.json")
    if isinstance(graph, list):
        counts: dict[str, int] = {}
        for record in graph:
            if isinstance(record, dict) and record.get("record_type") == "node":
                kind = str(record.get("node_type") or "node")
                counts[kind] = counts.get(kind, 0) + 1
        world["nodes"] = sum(counts.values())
        world["by_type"] = dict(sorted(counts.items()))
        world["ready"] = bool(world.get("id"))
    try:
        from tools.cosmos_bind import _git_head
        world["head"] = _git_head(root)
    except Exception:  # noqa: BLE001
        world["head"] = None
    out["world"] = world

    # Remembered items, with their state.
    records, malformed = cosmos_memory.load(root)
    items = cosmos_memory.effective(records)
    remembered = []
    for item in sorted(items.values(), key=lambda i: i.get("_line", 0)):
        remembered.append({
            "ref": item["id"], "kind": item.get("kind"), "state": item.get("state"),
            "statement": item.get("statement"), "about": list(item.get("about") or []),
            "line": item.get("_line"), "created_at": item.get("created_at"),
            "recorded_by": (item.get("provenance") or {}).get("harness"),
            "superseded_by": item.get("superseded_by"), "retracted_reason": item.get("retracted_reason")})
    out["memory"] = {"file": cosmos_memory.MEMORY_FILE, "exists": cosmos_memory.memory_path(root).is_file(),
                     "malformed_lines": malformed, "items": remembered,
                     "counts": {state: sum(1 for r in remembered if r["state"] == state)
                                for state in ("active", "superseded", "retracted")}}

    # Retrieval index freshness: read-only, never builds or refreshes.
    index: dict[str, Any] = {"built": False}
    try:
        from tools.cosmos_retrieval import index_path_for, status as retrieval_status
        if index_path_for(root).is_file():
            report = retrieval_status(root)
            fresh = report.get("freshness") or {}
            index = {"built": True, "unreadable": bool(report.get("unreadable")),
                     "stale": bool(report.get("stale", fresh.get("stale", False))),
                     "index_commit": fresh.get("index_commit"), "head": fresh.get("head"),
                     "built_at": fresh.get("built_at"), "changed_files": fresh.get("changed"),
                     "added_files": fresh.get("added"), "removed_files": fresh.get("removed"),
                     "backend": (report.get("backend") or {}).get("retrieval_backend")}
    except Exception as exc:  # noqa: BLE001 - shown, not hidden
        index = {"built": False, "error": f"{type(exc).__name__}: {exc}"}
    out["index"] = index

    # Memory maintenance findings (F-012), computed the same way as `cosmos memory check`.
    try:
        from tools import cosmos_memory_check
        out["maintenance"] = cosmos_memory_check.check(root)["findings"]
    except Exception as exc:  # noqa: BLE001 - shown, not hidden
        out["maintenance"] = []
        out["maintenance_error"] = f"{type(exc).__name__}: {exc}"

    # What the agent was given last.
    out["last_bind"] = _read_json(root / LAST_BIND_RELATIVE)

    # Project & gate status (H-33 / F-011 + F-017): live from docs/backlog.json, docs/handover.json, and events.jsonl.
    if (root / "docs" / "backlog.json").is_file() or (root / "docs" / "handover.json").is_file():
        try:
            from tools import cosmos_report
            out["status_report"] = cosmos_report.build(root)
        except Exception as exc:  # noqa: BLE001 - shown, not hidden
            out["status_report_error"] = f"{type(exc).__name__}: {exc}"
    return out


def _e(value: Any) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def render_html(data: dict[str, Any]) -> str:
    world, memory, index, last = data["world"], data["memory"], data["index"], data.get("last_bind")
    parts: list[str] = []
    add = parts.append

    add(f"<h1>{_e(data['project_name'])}</h1>")
    add(f"<p class=muted>What Cosmos knows about this project. Generated {_e(data['generated_at'])}. "
        f"Read-only: nothing here changes the project.</p>")

    add("<h2>The world</h2><dl>")
    add(f"<dt>State</dt><dd>{'ready' if world.get('ready') else 'not attached yet (open the project in your AI tool once)'}</dd>")
    add(f"<dt>Id</dt><dd>{_e(world.get('id') or 'none')}</dd>")
    add(f"<dt>Git HEAD</dt><dd>{_e((world.get('head') or 'unknown')[:12])}</dd>")
    if world.get("nodes") is not None:
        kinds = ", ".join(f"{k} {v}" for k, v in (world.get("by_type") or {}).items())
        add(f"<dt>Size</dt><dd>{_e(world['nodes'])} nodes ({_e(kinds)})</dd>")
    add("</dl>")

    counts = memory["counts"]
    add(f"<h2>Remembered items</h2><p class=muted>{_e(memory['file'])}: {counts['active']} active, "
        f"{counts['superseded']} superseded, {counts['retracted']} retracted"
        + (f", {memory['malformed_lines']} unreadable line(s)" if memory["malformed_lines"] else "") + ".</p>")
    if memory["items"]:
        add("<table><tr><th>State</th><th>Kind</th><th>Statement</th><th>About</th><th>Recorded</th><th>Line</th></tr>")
        for item in memory["items"]:
            note = ""
            if item["state"] == "superseded":
                note = f"<br><span class=muted>replaced by {_e(item['superseded_by'])}</span>"
            elif item["state"] == "retracted":
                note = f"<br><span class=muted>retracted: {_e(item['retracted_reason'])}</span>"
            add(f"<tr class='s-{_e(item['state'])}'><td><span class='tag {_e(item['state'])}'>{_e(item['state'])}</span></td>"
                f"<td>{_e(item['kind'])}</td><td>{_e(item['statement'])}{note}</td>"
                f"<td>{_e(', '.join(item['about']))}</td>"
                f"<td>{_e((item['created_at'] or '')[:10])} {_e(item['recorded_by'] or '')}</td>"
                f"<td>{_e(item['line'])}</td></tr>")
        add("</table>")
    else:
        add("<p>Nothing has been remembered yet. An agent records a decision with <code>cosmos_remember</code>, "
            "or you can run <code>cosmos remember \"...\"</code>.</p>")

    findings = data.get("maintenance") or []
    if findings:
        add(f"<h2>Needs attention</h2><p class=muted>{len(findings)} remembered item(s) may be stale or may disagree. "
            "Nothing was changed; <code>cosmos memory check</code> says how to fix each.</p><ul>")
        for finding in findings:
            add(f"<li><span class='tag retracted'>{_e(finding['type'])}</span> {_e(finding['detail'])}: "
                + "; ".join(_e(s) for s in finding["statements"]) + "</li>")
        add("</ul>")

    add("<h2>Search index</h2>")
    if not index.get("built"):
        add("<p>Not built" + (f" ({_e(index['error'])})" if index.get("error") else "")
            + ". Binding still works on names and remembered statements; build it with "
            "<code>cosmos retrieval build</code> for matching on file contents.</p>")
    else:
        verdict = "unreadable" if index.get("unreadable") else ("stale" if index.get("stale") else "current")
        add(f"<p><span class='tag {'active' if verdict == 'current' else 'retracted'}'>{_e(verdict)}</span> "
            f"built at commit {_e((index.get('index_commit') or '')[:12])} (HEAD is {_e((index.get('head') or '')[:12])}); "
            f"{_e(index.get('changed_files') or 0)} changed, {_e(index.get('added_files') or 0)} added, "
            f"{_e(index.get('removed_files') or 0)} removed since; backend {_e(index.get('backend'))}.</p>")

    add("<h2>What the agent was given last</h2>")
    if not last:
        add("<p>No task has been bound yet in this project (or the bundle was not recorded). It appears here after an "
            "agent calls <code>cosmos_bind</code>.</p>")
    else:
        add(f"<p class=muted>{_e(last.get('recorded_at'))}" + (f" by {_e(last.get('harness'))}" if last.get("harness") else "")
            + f"; status {_e(last.get('status'))}; world at {_e((last.get('head') or '')[:12])}.</p>")
        add(f"<p><b>Task:</b> {_e(last.get('task'))}</p>")
        if last.get("terms"):
            add(f"<p><b>Extra terms:</b> {_e(', '.join(last['terms']))}</p>")
        items = last.get("items") or []
        if items:
            add("<table><tr><th>#</th><th>Kind</th><th>Item</th><th>Why it was included</th></tr>")
            for n, item in enumerate(items, start=1):
                label = item.get("statement") or item.get("source") or ""
                src = f" <span class=muted>({_e(item.get('source'))})</span>" if item.get("source") and item.get("statement") else ""
                flag = " <span class='tag active'>always</span>" if item.get("project_wide") else ""
                add(f"<tr><td>{n}</td><td>{_e(item.get('kind'))}</td><td>{_e(label)}{src}{flag}</td><td>{_e(item.get('why'))}</td></tr>")
            add("</table>")
        else:
            add("<p>It returned no items.</p>")
        excluded = last.get("excluded") or {}
        reasons = "; ".join(f"{_e(count)} {_e(reason)}" for reason, count in (excluded.get("reasons") or {}).items())
        add(f"<p><b>Left out:</b> {_e(excluded.get('count', 0))}" + (f" ({reasons})" if reasons else "") + ".</p>")
        if last.get("text"):
            add(f"<details><summary>The exact text the agent received</summary><pre>{_e(last['text'])}</pre></details>")

    status_report = data.get("status_report")
    if status_report:
        items_s = status_report.get("items") or {}
        counts_s = items_s.get("counts") or {}
        duties_s = status_report.get("duties") or {}
        gate_s = status_report.get("gate") or {}
        add("<h2>Project &amp; gate status</h2>")
        add(f"<p class=muted>Features: {_e(counts_s.get('feature:done', 0))} done, {_e(counts_s.get('feature:open', 0))} open. "
            f"Failures: {_e(counts_s.get('failure:done', 0))} fixed, {_e(counts_s.get('failure:open', 0))} open. "
            f"Agent-held duties: {_e(len(duties_s.get('remaining') or []))} of {_e(duties_s.get('total', 0))} remain; "
            f"{_e(duties_s.get('handed_over', 0))} handed over to checks.</p>")
        nxt_item = items_s.get("next")
        if nxt_item:
            add(f"<p><b>Next to build:</b> {_e(nxt_item.get('id'))} &mdash; {_e(nxt_item.get('title'))}</p>")
        claims_s = status_report.get("claims") or []
        if claims_s:
            add("<p><b>Active claims:</b> " + "; ".join(f"{_e(c.get('item'))} by {_e(c.get('session'))}" for c in claims_s) + "</p>")
        prs_s = gate_s.get("pull_requests") or []
        if prs_s:
            add("<table><tr><th>PR</th><th>Gate state</th><th>SHA</th><th>Detail</th></tr>")
            for pr in prs_s[-12:]:
                add(f"<tr><td>#{_e(pr.get('pr'))}</td><td><span class='tag'>{_e(pr.get('state'))}</span></td>"
                    f"<td><code>{_e(pr.get('sha') or '')}</code></td><td>{_e(pr.get('detail') or '')}</td></tr>")
            add("</table>")
        else:
            add("<p class=muted>No pull request gate events recorded.</p>")
    elif data.get("status_report_error"):
        add(f"<h2>Project &amp; gate status</h2><p class=muted>Unavailable ({_e(data['status_report_error'])}).</p>")

    body = "\n".join(parts)
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Cosmos: {_e(data['project_name'])}</title>
<style>
:root{{--bg:#fff;--fg:#1b1f24;--muted:#5b6570;--line:#d8dee4;--ok:#1a7f37;--bad:#9a6700;--card:#f6f8fa}}
@media (prefers-color-scheme:dark){{:root{{--bg:#0d1117;--fg:#e6edf3;--muted:#8b949e;--line:#30363d;--ok:#3fb950;--bad:#d29922;--card:#161b22}}}}
body{{background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,sans-serif;max-width:60rem;margin:0 auto;padding:1rem 16px 3rem}}
h1{{margin:.5rem 0 0}}h2{{margin-top:2rem;border-bottom:1px solid var(--line);padding-bottom:.2rem}}
.muted{{color:var(--muted)}}table{{border-collapse:collapse;width:100%;display:block;overflow-x:auto}}
th,td{{border-bottom:1px solid var(--line);padding:.4rem .6rem;text-align:left;vertical-align:top}}
.tag{{border:1px solid var(--line);border-radius:4px;padding:0 .4rem;font-size:.85em}}
.tag.active{{color:var(--ok)}}.tag.superseded,.tag.retracted{{color:var(--bad)}}
tr.s-superseded td,tr.s-retracted td{{opacity:.7}}
dl{{display:grid;grid-template-columns:8rem 1fr;gap:.2rem 1rem}}dt{{color:var(--muted)}}dd{{margin:0}}
pre{{background:var(--card);padding:.8rem;overflow-x:auto;white-space:pre-wrap}}code{{background:var(--card);padding:0 .25rem}}
</style></head><body>
{body}
</body></html>
"""


def render_text(data: dict[str, Any], page: Path | None = None) -> str:
    world, memory, index, last = data["world"], data["memory"], data["index"], data.get("last_bind")
    lines = [f"Cosmos: {data['project_name']}",
             f"  world: {'ready' if world.get('ready') else 'not attached yet'}"
             + (f", {world['nodes']} nodes" if world.get("nodes") is not None else "")
             + f", HEAD {(world.get('head') or 'unknown')[:12]}"]
    c = memory["counts"]
    lines.append(f"  remembered: {c['active']} active, {c['superseded']} superseded, {c['retracted']} retracted")
    for item in memory["items"]:
        if item["state"] == "active":
            lines.append(f"    - [{item['kind']}] {item['statement']}")
    if not index.get("built"):
        lines.append("  search index: not built")
    else:
        verdict = "unreadable" if index.get("unreadable") else ("stale" if index.get("stale") else "current")
        lines.append(f"  search index: {verdict} (built at {(index.get('index_commit') or '')[:12]})")
    if last:
        lines.append(f"  last task given to an agent: {last.get('task')}")
        lines.append(f"    {len(last.get('items') or [])} item(s) given, {(last.get('excluded') or {}).get('count', 0)} left out")
    else:
        lines.append("  last task given to an agent: none recorded yet")
    status_report = data.get("status_report")
    if status_report:
        items_s = status_report.get("items") or {}
        duties_s = status_report.get("duties") or {}
        nxt_item = items_s.get("next")
        lines.append(f"  status: {len(duties_s.get('remaining') or [])} of {duties_s.get('total', 0)} duties held"
                     + (f", next {nxt_item.get('id')}" if nxt_item else ""))
    if page is not None:
        lines.append(f"  page: {page}")
    return "\n".join(lines)


def write_page(root: Path | str, data: dict[str, Any] | None = None) -> Path:
    root = Path(root).resolve()
    data = data or collect(root)
    page = root / PAGE_RELATIVE
    page.parent.mkdir(parents=True, exist_ok=True)
    temp = page.with_name(page.name + f".{os.getpid()}.tmp")
    temp.write_text(render_html(data), encoding="utf-8")
    os.replace(temp, page)
    return page


def run(root: Path | str, *, as_json: bool = False, write: bool = True) -> tuple[str, Path | None]:
    """The text ``cosmos observe`` prints, and the page path (None when nothing was written)."""
    root = Path(root).resolve()
    data = collect(root)
    # Never create .cosmos in a project that is not attached: that would litter a repo Cosmos has not been used in.
    page = write_page(root, data) if write and (root / ".cosmos").is_dir() else None
    if as_json:
        return json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False), page
    return render_text(data, page), page
