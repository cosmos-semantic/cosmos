# Cosmos Derived Indexes, Maps, and Navigation Rebuilding

**Task:** P5.06  
**Status:** Normative Phase 5 maintenance contract

## Purpose

Derivative surfaces make Cosmos easier and faster to navigate.

They are disposable views over canonical state.

## Derivative classes

Reference classes:

- `semantic_lookup_index`
- `relation_adjacency_index`
- `scope_index`
- `authority_index`
- `lifecycle_index`
- `task_governor_index`
- `provenance_index`
- `graph_map`
- `search_projection`
- `maintenance_review_queue`

## Core authority rule

Every derivative surface has:

~~~text
authority.class = derived
~~~

It cannot become a competing canonical source.

If derivative and canonical state disagree:
- canonical state wins;
- derivative is stale/invalid and must be rebuilt.

## Build manifest

~~~text
DerivativeBuildManifest
- surface_id
- surface_kind
- builder_policy_version
- source_environment_revision
- source_refs / source_selectors
- built_at
- content_digest
- entry_count
- status
- diagnostics[]
~~~

## Source traceability

Every derivative entry must resolve back to one or more canonical source refs.

For compact aggregate indexes, traceability may be:
- per entry; or
- through deterministic build manifest + source selector/revision.

No generated statement may be presented as canonical Knowledge.

## Deterministic rebuild

Given identical:
- canonical revision;
- builder policy;
- source revisions/selectors;

the reference builder produces semantically identical derivative output.

Ordering must be deterministic where serialized.

## Full rebuild

Recompute the entire derivative surface from canonical state.

Use when:
- builder policy changes;
- integrity/parity fails;
- broad invalidation occurs;
- surface provenance is uncertain.

## Incremental rebuild

Use ChangedStateSet to update only affected derivative entries.

An incremental build must produce the same semantic result as a full rebuild over the final canonical revision.

This equivalence is a verification requirement.

## Invalidation triggers

Invalidate affected derivative entries/surfaces on:

- Node create/update;
- Edge create/remove;
- lifecycle change;
- scope change;
- authority/provenance change;
- external-source refresh;
- builder policy change.

## Stale derivative detection

A derivative surface is stale if:

- source_environment_revision is behind and affected sources changed;
- source revision no longer matches;
- referenced canonical ref disappeared/changed incompatibly;
- builder policy version changed;
- parity verification fails.

Stale derived state must not be silently used as current authority.

## Edit prohibition

Generated derivative files/surfaces are not canonical editing locations.

If a human/agent wants to change meaning:
- edit the canonical source through governed semantics;
- rebuild derivative output.

Direct edits to generated output are discarded on rebuild and must not be interpreted as Knowledge changes.

## Graph map

A graph map may contain:

- Node IDs/types/labels;
- Edge IDs/types/directions;
- lifecycle state;
- authority class;
- provenance links;
- binding/reachability annotations;
- maintenance findings;
- layout coordinates.

Layout coordinates/style are presentation data only.

The graph map can support the future "second brain" visualization without becoming architecture authority.

## Visualization boundary

A visualization may:
- click/traverse nodes;
- show edges;
- filter by scope/lifecycle/authority;
- animate binding/maintenance paths;
- show provenance and supersession history.

It must source semantics from canonical refs/derived rebuild output.

The visualization itself is not required for Phase 5 success.

## Rebuildability test

A derivative surface passes rebuildability if:

1. delete/ignore existing derivative output;
2. read only canonical state + builder policy;
3. rebuild;
4. obtain the same semantic entries/digest under deterministic serialization.

No canonical information may be lost by deleting derivative state.

## Parity test

For incremental rebuild:

1. apply changed-state set incrementally;
2. independently full rebuild from same final canonical revision;
3. compare semantic entries.

Expected:
`incremental == full`

## Broken derivative reference

If derivative entry points to missing canonical source:
- surface fails integrity;
- rebuild/diagnose;
- never repair canonical state to make a bad index "true."

## Maintenance ordering

Derivative rebuild runs only after all committed canonical maintenance changes for that cycle are settled.

Reachability regression runs against:
- canonical state; and
- current rebuilt navigation indexes where binder acceleration uses them.

## Verification

**PASS:** every derivative surface is explicitly derived and source-traceable.

**PASS:** deleting/rebuilding derivative state loses no canonical Knowledge.

**PASS:** stale derivative state is detectable.

**PASS:** incremental and full rebuilds must be semantically equivalent.

**PASS:** graph maps support future visualization without becoming a critical dependency or authority.

Next: **P5.07 — Define context-reachability regression maintenance**.
