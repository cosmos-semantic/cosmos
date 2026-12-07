# Cosmos Task Anchoring

**Task:** P3.02  
**Status:** Normative Phase 3 context-binding contract

## Purpose

Task anchoring determines where context discovery begins.

A **Task anchor** is a Node that gives the Task a trustworthy semantic starting point.

A **seed set** is the ordered set of anchors used by candidate discovery.

Anchoring does not decide final relevance or selection.

## Anchor sources

Anchors are resolved in this priority order.

### A1 — Explicit Task semantic relations

Canonical Edges from the Task such as:

- `core.about`
- `core.changes`
- `core.depends_on`
- `core.requires`
- `core.governed_by`
- domain-specific relations explicitly declared anchor-capable

These are strongest because they are durable graph assertions.

### A2 — Intrinsic Task references

Task structural references that directly identify semantic objects, such as:
- `requested_by_ref` for requester context when relevant to policy/governance;
- completion/evidence refs only for follow-up/audit Tasks, not automatically for every Task.

Intrinsic refs are not automatically primary anchors. Their semantic role must justify anchoring.

### A3 — Explicit Task scope/target metadata

A Task may declare target refs or scope refs through a Phase 3 binding request envelope or namespaced Task extension.

Such refs must resolve to existing Nodes.

The binding request envelope is transient input; it does not redefine the Task schema.

### A4 — Explicit Artifact/resource target

When the user objective names or selects an Artifact/resource through a UI/tool boundary, the resolved Cosmos Artifact/Entity Node becomes an explicit anchor.

External objects must first resolve through an existing Cosmos Node or a temporary imported/reference Node that preserves external authority.

### A5 — Objective-derived inferred anchors

If explicit anchors are insufficient, a binder may interpret the Task objective and map mentions to existing Cosmos Nodes.

Inference rules:

1. inference searches only known graph/index records;
2. the result must resolve to stable Cosmos IDs;
3. every inferred anchor records the matched phrase/signals and confidence/diagnostic basis;
4. inference never creates new canonical Nodes silently;
5. ambiguity is preserved rather than guessed away.

## Explicit versus inferred anchors

Each SeedEvidence entry records:

- `seed_ref`
- `source_kind`: `explicit_edge`, `intrinsic_ref`, `explicit_scope`, `explicit_target`, `objective_inference`
- `source_ref` or source field/path
- `matched_text` when objective-derived
- `confidence` only if the resolver has a defined scoring meaning
- `priority`
- `reason`

## Seed set

The seed set is:

1. deduplicated by Cosmos ID;
2. ordered by anchor source priority;
3. stable for the same Task/graph state and same inference policy version;
4. recorded in the Binding Record.

## Anchor-capable relations

Core relations that normally create Task anchors when they originate from the Task:

| Relation | Anchor target meaning |
|---|---|
| `core.about` | semantic subject of the Task |
| `core.changes` | object intended to change |
| `core.depends_on` | prerequisite/dependency |
| `core.requires` | required semantic object |
| `core.governed_by` | governing Knowledge |

Other relations may be used when their registry definition explicitly supports anchoring.

## Multi-anchor Tasks

A Task may legitimately have several anchors.

Example:

~~~text
Task --core.changes--> Authentication Subsystem
Task --core.about--> Project A
Task --core.requires--> Repository Artifact
~~~

Candidate discovery starts from all anchors rather than forcing one "primary" object.

## Ambiguity

If objective inference yields multiple plausible Nodes for the same semantic mention and no durable relationship disambiguates them:

- mark the anchor resolution `ambiguous`;
- preserve the candidate refs and evidence;
- do not choose arbitrarily;
- if the ambiguity affects mandatory context, return `failed_anchor`;
- otherwise the unresolved ambiguity may be surfaced for later clarification if the binding policy permits.

## No-anchor behavior

A Task with no explicit anchor and no sufficiently resolved inferred anchor returns:

`failed_anchor`

The binder must not compensate by loading broad environment context.

"No anchor" is preferable to pretending the whole Cosmos is relevant.

## External-source anchoring

An external locator is not itself a graph anchor.

To anchor on external state:
1. resolve or create an appropriately governed Cosmos Node/Artifact reference;
2. preserve `authority.class = external` where the external source remains authoritative;
3. anchor using the Cosmos ID.

This keeps traversal graph-addressable without authority capture.

## Requester as anchor

The Task requester is not automatically a domain anchor.

It becomes an anchor only when identity/role is semantically relevant, for example:
- user-specific policy;
- access/capability semantics;
- preference Knowledge explicitly scoped to that Actor.

This prevents every personal history item from entering every Task merely because the same person requested it.

## Anchor evidence result

Anchoring returns:

~~~text
AnchorResult
- status: resolved | ambiguous | failed
- task_ref
- seeds[]
- seed_evidence[]
- unresolved_candidates[]
- policy_version
~~~

This is a Phase 3 logical result, not a new canonical Phase 2 primitive.

It becomes part of the later Binding Record.

## Separation from later stages

Anchoring answers:

> Where should discovery begin?

It does not answer:
- what else to traverse — P3.03;
- whether discovered context applies — P3.04;
- what is mandatory — P3.05;
- what optional context to select — P3.06.

## Verification examples

### Explicit Task target

Task → `core.changes` → Authentication Subsystem.

Result: Authentication Subsystem is an explicit seed.

### Objective-only Task

Objective: "Review Project A authentication policy."

If `Project A` and `Authentication Policy` uniquely resolve in the graph, they may become inferred seeds with recorded evidence.

### Ambiguous project

Objective: "Update Portal authentication."

If two Entity Nodes named Portal exist and no Task relationship disambiguates them, result is ambiguous rather than arbitrary selection.

### Unanchored generic request

Objective: "Improve things."

No semantic target can be resolved.

Result: `failed_anchor`; do not load the entire graph.

## Verification gates

**PASS:** representative Tasks produce explicit seeds or explicit unresolved/failure outcomes.

**PASS:** seed resolution records durable/reproducible evidence and never relies on hidden session memory.

**PASS:** anchoring stops before applicability/ranking/final selection.

## Conclusion

Task anchoring is fixed.

Next: **P3.03 — Define candidate discovery and graph traversal**.
