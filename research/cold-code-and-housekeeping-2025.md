# Cold code, duplicates, and the housekeeping problem

## Purpose

User described a recurring real-world problem that motivated Cosmos in the first place: multiple agents, no persistent memory, each one reconstructing the project, each one leaving its own scattered files behind. After enough cycles, the user cannot tell:

- which files belong to the current implementation,
- which files are superseded,
- which files are duplicates of each other,
- which files are simply orphaned because nothing currently references them.

The user explicitly asked for a Cosmos capability that surfaces this -- **without** Cosmos ever mutating, deleting, merging, or making a usefulness judgment on the users behalf.

Doctrine: P1.08 (four-class research record). Decisions are flagged explicitly. Interpretations are flagged explicitly. No claim is silently elevated to a decision.

## The problem in the users words (paraphrased)

> After ten different agents reconstructing a project, each one misses an item and creates a folder somewhere else. I end up with folders scattered across my machine. I dont know which one works for the project. If I delete this one what happens. I have projects on my machine that are scattered all over and if I were to go to production I dont know which files I can clean out. Even on my GitHub there are things that I dont know are they useful to the current implementation.

> There are certain files that are on my machine that I dont even understand what they do but Im afraid to delete them because I dont know the consequence and I have no way of finding out.

External claim paraphrase. The users lived experience with replaceable agents and absent persistent memory produced these artefacts. The complaint is the motivation for Cosmos; it is not novel research.

## What Cosmos is structurally positioned to do

### 1. Reachability signal (cheap, near-free)

Cosmos already records, per node in the world graph:

- `lifecycle_state` on knowledge nodes (`candidate | validated | active | stale | superseded`),
- `task_state` on task nodes (`pending | active | blocked | completed | cancelled`),
- inbound and outbound edges with `relation_type`,
- `temporal.created_at` and `provenance[].observed_at`.

Reachability is a pure graph traversal. A node is **live** if:

- it has `lifecycle_state: active`, OR
- any inbound edge source is live, OR
- it has temporal activity inside a configurable activity window (proposed default: 30 days).

A node is **cold** if it is not in the live set and has no inbound edges at all.

A node is **superseded / stale / candidate** if `lifecycle_state` says so (pass-through, no traversal).

Tasks use `task_state` as the verdict (pass-through).

**Why this is near-free**: the data is already on every node. The computation is a single fixpoint over inbound-edge sources plus an activity-window scan.

**Why it is also limited**: a node with no inbound edges is not necessarily cold; it could be a brand-new candidate. The fixpoint must distinguish no edges yet from no edges ever. For the first cut, treat zero inbound edges as a candidate reachability, not cold.

### 2. Near-duplicate signal (half-free)

Identifying duplicates requires hashing content and matching paths. Cosmos already records `artifact.locations[]` with file paths. Hashing every observed artifact is the new work. Once hashes exist, exact duplicates are a constant-time lookup.

Identifier-level duplicates (same display name + same node type, but different paths) are cheaper: a single pass over the graph keyed by `(node_type, display_name)`.

**Why this is half-free**: the structural matching is trivial; content hashing needs the capture hook or a new ingest pass.

**Why it is also limited**: hash collisions across semantically distinct files (e.g., two empty files, or two `__init__.py` files with identical default content) produce false positives. Identifier-level matching produces false positives when names happen to collide.

### 3. Quarantine / taxonomy layer (the only real lift)

This is the part that requires a real decision and a real schema addition:

- a `quarantined` lifecycle state (NOT currently in `cosmos-record.schema.json` -- canonical enum today is `candidate | validated | active | stale | superseded`),
- a `duplicate-of` edge `relation_type` (NOT currently in the schema -- current edge types observed in fixtures are `core.contains`, `core.implemented_in`, `core.governed_by`, `core.supersedes`, `core.about`, `core.produces`, `core.verifies`),
- operator workflows to apply quarantine, to list quarantine candidates, and to **reverse** quarantine.

**Why this is the only real lift**: it adds two primitives to the schema and requires an explicit governance path. It is not optional and not free; it must be decided.

## Cosmos interpretation

### Interpretation I-01

The housekeeping problem is not unique to the user. Every project that has survived multiple agent generations accumulates this residue. The structural fix is the same in every case: separate what is currently used from what is currently present, and give the user a way to act on the second list without forcing the first to change.

### Interpretation I-02

Reachability and near-duplicate signals are **advisory**. They are operator-derived JSON output. They do not modify the world graph and do not require a schema change. They can ship without any canonical decision because they do not introduce a new authoritative fact.

### Interpretation I-03

Quarantine is the *only* part that is canonical. It introduces new authoritative facts (node X is quarantined, node Y is duplicate-of Z). Until quarantine is adopted as a Cosmos decision with the schema change and the operator workflow, the signal layer should remain output-only and never promoted into the graph.

### Interpretation I-04

The users framing -- surface, do not act -- is the right governance line. Cosmos surfaces candidates; the human decides. The same rule that governs `PerformedEffect` (every effect has an explicit `capability_ref`) should govern housekeeping actions: nothing happens without an authorized capability. If no capability exists yet, nothing happens.

## Cosmos decisions

### Decision: none yet.

The honest-comparison research record was filed with the same posture. This record takes the same posture. The signal layer (reachability, near-duplicate) is being built because it is non-canonical output. The quarantine layer is **not** being built -- it is described here so the next conversation has a clean starting point, but adopting it requires a Cosmos decision that this record does not and cannot make.

## What is being built now

### `tools/cosmos_reachability.py`

A thin operator command that:

- accepts a world name (`personal` / `developer` / `company` / `self_hosting`) and/or a project manifest path (attached Developer Cosmos via `load_environment_pack`),
- loads the world graph,
- emits per-node reachability verdicts using the four-pass algorithm:
  1. pass-through: any node with `lifecycle_state` set or `task_state` set -- verdict is that value (no traversal);
  2. live-set fixpoint: a node is `live` if (a) itself has `lifecycle_state: active` or `task_state: active/pending/blocked`, OR (b) any inbound edge source is `live`, OR (c) has recent temporal activity inside `--window-days` (default 30);
  3. cold default: nodes not in live-set AND no inbound at all -- `cold`;
  4. duplicate flag: cold node with a peer of same `node_type` and overlapping `display_name` where the peer is `superseded`/`stale` -- `quarantined_candidate` (flag only, not a new lifecycle state).
- writes Cosmos-shaped JSON to stdout (one verdict record per node, plus a per-node summary).
- reuses `reference_self_hosting.repository_root()` and `reference_environment_harness.load_environment_pack`. No new dependencies.

### Output, not mutation

The command never touches the world graph. It never writes a quarantine record. It never edits a `lifecycle_state`. It is the Observatory reports a duplicate function. If the user wants to act on the report, they invoke a future quarantine command -- which does not exist yet and which requires the schema change described above.

## Unresolved hypotheses

### Hypothesis H-01

A quarantine lifecycle state and a `duplicate-of` edge `relation_type` are the right primitives, and the cost of adding them to the schema is justified by the users stated problem.

**What would support it**: a single concrete scenario where quarantine prevents a real loss of the users time.

**What would falsify or weaken it**: a scenario where the same outcome is achievable by operator-side output only, without schema change, because the user is willing to make quarantine decisions outside Cosmos.

### Hypothesis H-02

The whole-machine toggle the user mentioned (Cosmos unleashed onto the entire computer) is the same engine with a wider capture preset, not a new engine.

**What would support it**: a `cosmos.toml` preset that fills `capture.roots` with the machine root and loosens `capture.ignore`, demonstrated working against a sample machine state.

**What would falsify or weaken it**: a constraint that fundamentally changes the capture model (e.g., capture must respect OS-level file permissions or follow symlinks across mount boundaries in a way the current hook does not).

### Hypothesis H-03

Reachability verdicts should be promoted into the world graph as `cosmos.evidence/1` records, not just emitted to stdout.

**What would support it**: a reason for the Observatory or downstream tooling to query verdicts as world state instead of regenerating them.

**What would falsify or weaken it**: a reason to keep verdicts ephemeral because they are derived from other world state (re-derivation is cheap and authoritative).

## Limitations

- The activity-window default (30 days) is a guess. The user has not specified their session cadence. It is configurable via `--window-days` and should stay so.
- The duplicate flag uses identifier matching only in the first cut. Content hashing is out of scope for this turn and is documented as half-free work.
- Cold is currently defined as not live AND no inbound. A node with no inbound edges that was just created today should not be cold. The first cut does not attempt to distinguish these because the world fixtures used for verification all have a temporal record, but this is a known caveat.

## From this research record to a Cosmos decision (if any)

If the user wants quarantine, the next step is to draft the two schema additions (`lifecycle_state: quarantined`, edge `relation_type: core.duplicate_of`), draft the capability envelope for the quarantine operator command, and route both through the normal governance path. This record does not do that.
