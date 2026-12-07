# Cosmos Observatory

The Cosmos Observatory is the read-only visualization surface for **Cosmos 1.5**.

It renders the same semantic records already used by Cosmos as a dark rotating constellation:

- **Cosmos** — the live self-hosting repository projection;
- **Personal Cosmos** — the Phase 8 Personal proof world;
- **Developer Cosmos** — the Phase 8 Developer proof world;
- **Company Cosmos** — the Phase 8 Company proof world.

## Run

From the repository root:

```bash
python -m tools.reference_observatory
```

Open:

```text
http://127.0.0.1:8765
```

To light up the context selected by a real runtime:

```bash
python -m tools.reference_observatory \
  --runtime-db /path/to/cosmos-runtime.sqlite3
```

The browser polls the durable SQLite Binding/Event state and highlights selected semantic refs.

## Read-only guarantee

The Observatory HTTP server supports only `GET` and `HEAD`.

`POST`, `PUT`, `PATCH`, and `DELETE` return HTTP 405.

It has no endpoint that writes graph records, runtime state, files, Knowledge, Capabilities, or effects.

## Execution trace versus model reasoning

The lower drawer shows **observable Cosmos execution trace**:

- objective;
- episode state;
- selected ContextBundle refs/roles;
- authorization decision summaries;
- PerformedEffect summaries;
- candidate-learning/maintenance event summaries.

It does **not** expose or attempt to reconstruct a model's private chain-of-thought.

## Interaction

- drag to orbit;
- scroll to zoom;
- click a star for semantic details;
- switch between worlds or show all four;
- pause/resume slow rotation.

Activated context nodes become brighter and their connecting edges glow.
