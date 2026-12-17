# Cosmos 1.5 Observatory Verification

**Task:** V1.5.02 — Build the read-only Cosmos Observatory  
**Executable reference:** `tools/reference_observatory.py`  
**Static surface:** `tools/observatory/`  
**Tests:** `runtime/tests/test_cosmos15_observatory.py`

## Purpose

The Observatory makes the Cosmos world visible without becoming a new source of semantic truth or a control plane.

Its visual language follows the approved Cosmos 1.5 concept:

- black night-sky background;
- semantic Nodes rendered as stars;
- typed Edges rendered as constellation connections;
- slow whole-world rotation;
- activated ContextBundle Nodes become bright/pulsing;
- active connecting Edges glow;
- click-to-inspect Node metadata.

## Worlds

The Observatory maps four existing worlds with no domain-specific runtime fork:

1. **Cosmos** — the live Phase 9 repository projection.
2. **Personal Cosmos** — the Phase 8 Personal proof graph.
3. **Developer Cosmos** — the Phase 8 Developer proof graph.
4. **Company Cosmos** — the Phase 8 Company proof graph.

The All Worlds view renders them as distinct constellations inside one visual space.

## Read-only boundary

The server exposes:

- `GET /api/status`
- `GET /api/graph?world=...`
- `GET /api/activation`
- static UI assets through `GET` / `HEAD`

Mutation methods `POST`, `PUT`, `PATCH`, and `DELETE` return HTTP 405.

No Observatory path can:

- write semantic graph state;
- write runtime SQLite state;
- create/update Knowledge;
- authorize effects;
- invoke adapters;
- modify repository files.

## Live activation

When started with `--runtime-db`, the Observatory opens the durable SQLite database in read-only mode.

It polls the latest Binding snapshot and event stream and exposes:

- objective;
- episode state;
- selected semantic refs;
- ContextBundle roles;
- authorization decision summaries;
- PerformedEffect summaries;
- candidate-learning and maintenance handoff summaries.

This provides a faithful "what Cosmos is using now" view.

It does **not** expose, infer, or reconstruct private model chain-of-thought.

## Architecture impact

The frozen Cosmos 1.5 semantic/runtime core is unchanged.

The Observatory consumes existing projection, fixture, Binding Record, and Event structures only.

`tools/verify_cosmos15_baseline.py` must remain green.

## Verification gates

- Personal, Developer, Company, and self-hosting worlds all render from canonical records.
- All-world aggregation preserves world identity.
- runtime activation reads selected refs/roles/events from durable SQLite state.
- HTTP mutation methods are rejected.
- the UI states that execution trace is not private model reasoning.
- Cosmos 1.5 frozen-core verification remains green.
- complete runtime regression remains green.
