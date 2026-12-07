# Cosmos ContextBundle Construction

**Task:** P3.07  
**Status:** Normative Phase 3 context-binding contract

## Purpose

ContextBundle construction turns the completed Phase 3 selection result into the Phase 2 `cosmos.context_bundle/1` semantic record.

The bundle is the semantic package intended for later execution.

It is **derived context**, not canonical Knowledge.

## Required Phase 2 structure

A ContextBundle has:

- stable Cosmos ID;
- `schema = cosmos.context_bundle/1`;
- `node_type = context_bundle`;
- `authority.class = derived`;
- `authority.source`;
- provenance with `derived_from`;
- `task_ref`;
- `bound_at`;
- `items[]`;
- optional Actor and Capability refs;
- optional rendered Artifact ref.

Phase 3 does not redefine this schema.

## Bundle authority

Default:

~~~text
authority.class = derived
authority.source = task_ref
~~~

Provenance includes:
- Task;
- selected source records;
- binding policy/trace Artifact if persisted;
- other canonical sources required by Phase 2 provenance rules.

The bundle never becomes the source authority for its items.

## ContextItem mapping

Every selected semantic record maps to exactly one ContextItem per semantic role unless the same source legitimately serves multiple distinct roles required by policy.

ContextItem:

- `source_ref`
- `role`
- optional `source_revision`

Allowed Phase 2 roles:
- `governing`
- `constraint`
- `supporting`
- `artifact`
- `history`
- `reference`

### Role mapping

| Phase 3 classification | ContextItem role |
|---|---|
| applicable governing policy/rule/decision | `governing` |
| explicit Task constraint / effect semantic constraint | `constraint` |
| evidence/supporting Knowledge/Event | `supporting` |
| Task-relevant Artifact | `artifact` |
| stale/superseded/conflict history | `history` |
| informational semantic object | `reference` |

Capability records may be included by `capability_refs` and, when their content itself must be exposed as context, as a `constraint` ContextItem.

## Source revision

`source_revision` is required when:

- source is externally authoritative and a version/revision is available;
- source Artifact revision affects reproducibility;
- canonical record representation is mutable and a durable revision marker is available.

When no revision mechanism exists, the Binding Record must preserve:
- source ID;
- temporal metadata;
- graph/environment revision used for binding.

## Semantic ordering

Bundle `items` use deterministic order:

1. governing
2. constraint
3. supporting
4. artifact
5. reference
6. history

Within a role:
1. mandatory before optional;
2. descending optional relevance score;
3. ascending semantic hop count;
4. lexicographic Cosmos ID.

Ordering is provider-neutral.

## No hidden prompt semantics

The ContextBundle does not contain:
- model-specific role messages;
- chain-of-thought instructions;
- hidden reasoning templates;
- provider token-control fields.

A later Phase 7 renderer may convert the semantic bundle into provider-specific messages/prompts.

The renderer must preserve the semantic content/authority of the bundle.

## Rendered Artifact

If later execution persists the actual rendered prompt/package:

- it is represented as an Artifact;
- `rendered_artifact_ref` points to it;
- the Artifact is derivative execution evidence;
- it does not become canonical Knowledge.

## Bundle status versus binding status

A ContextBundle is created only for binding results that can proceed:

- `success`
- `success_with_unresolved_context`

For:
- `failed_anchor`
- `failed_mandatory_unreachable`
- `failed_mandatory_over_budget`
- `failed_integrity`

the Binding Record is produced, but a normal executable ContextBundle is not claimed.

## Integrity conditions

Before bundle emission:

1. all item refs resolve;
2. every item was selected;
3. every applicable mandatory item is represented;
4. no duplicate source-role pair exists;
5. authority is derived;
6. provenance traces to source records;
7. bundle Task matches binding Task;
8. declared semantic budget is satisfied;
9. unresolved mandatory conflict is explicitly represented if result permits continuation.

## Bundle digest

If `content_digest` is used, it hashes a deterministic canonical JSON representation of the semantic bundle data.

The digest is evidence of bundle identity, not Cosmos semantic identity.

## Verification gates

**PASS:** each bound source has one explicit semantic role and deterministic ordering.

**PASS:** ContextBundle remains derived and preserves source authority rather than copying authority to itself.

**PASS:** semantic bundle construction is provider-neutral; rendering belongs to Phase 7.
