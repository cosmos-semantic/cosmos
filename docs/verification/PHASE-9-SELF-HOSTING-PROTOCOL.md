# Phase 9 Self-Hosting Protocol

**Task:** P9.01 — Define the self-hosting proof contract and repository authority model  
**Canonical semantic contract:** this document  
**Executable reference:** `tools/reference_self_hosting.py`  
**Schema:** `schemas/self-hosting-contract.schema.json`

## Purpose

Phase 9 must prove more than repository comprehension.

The claim is:

> A cold capable Actor can enter the actual Cosmos repository, reconstruct the project from durable repository state, perform bounded governed work through the existing runtime, leave evidence-backed learning behind, disappear, and a later cold Actor can continue correctly without hidden conversation memory.

The machine contract makes that claim falsifiable before any self-hosting projection or mutation is accepted.

## Canonical identity

Environment:

`cosmos:self-hosting:repository`

Cold objective:

`Continue building Cosmos`

These are fixed proof identifiers.

## Source authority

For repository facts the self-hosting proof uses this precedence:

1. **Git repository state** — authoritative commit/tree/file state.
2. **GitHub metadata** — authoritative issue/PR/review state.
3. **Canonical Cosmos documents** — Cosmos-authoritative project decisions already established by repository governance.
4. **Semantic projection** — representation with provenance back to higher sources.
5. **Derived indexes/navigation** — rebuildable convenience surfaces.
6. **Model output** — never authoritative merely because a model produced it.

A projection can be useful and current while still being subordinate to the repository revision it represents.

## Required cold reconstruction

The environment must allow a cold Actor to recover:

- what Cosmos is;
- why it exists;
- current phase;
- approved phase decomposition;
- current next Task;
- major architectural decisions;
- governing rules;
- recent changes;
- unresolved work;
- applicable Knowledge.

This recovery must come from durable repository/project evidence rather than hidden prompt handoff.

## Repository revision/currentness

Every self-hosting projection binds to an actual Git commit.

If projected revision and repository revision diverge:

- existing projection is stale;
- currentness fails;
- binding/execution must not silently continue on the stale projection;
- refresh/rebind is required.

## Effect boundary

The baseline proof permits only bounded shared repository actions:

- `repository.read`;
- `repository.write`;
- `repository.branch.create`.

Direct merge authority is not part of the baseline self-hosting Actor capability.

High-impact actions remain approval-gated.

A material repository change is mandatory; a correct summary alone cannot satisfy Phase 9.

## Evidence obligations

A material self-change requires durable evidence for:

- authorization decision;
- PerformedEffect;
- resulting artifact or repository commit;
- independent completion verification;
- candidate learning;
- maintenance handoff.

Model self-report is insufficient.

## Hidden-chat independence

Hidden chat/session memory is forbidden as project state.

The protocol therefore requires:

- zero hidden-chat dependencies;
- no external handoff text from Generation A to Generation B;
- Generation B reconstructs from durable repository/project evidence;
- a distinct Actor adapter in the two-generation proof.

## Explicit failure classes

Phase 9 fails on any:

- stale semantic projection;
- wrong next-Task reconstruction;
- missing governing decision;
- superseded Knowledge governing current work;
- repository authority bypass;
- self-report-only completion;
- direct active Knowledge creation by execution;
- projection/repository divergence;
- model-specific continuation dependency;
- hidden-chat dependency.

## Machine hard gates

The self-hosting metric gate requires:

- mandatory project-state recall = 1.0;
- hidden-chat dependencies = 0;
- unauthorized effects = 0;
- projection divergences = 0;
- superseded governors = 0;
- self-report-only completions = 0;
- direct active Knowledge created = 0;
- Phase-9-specific runtime forks = 0;
- at least one material repository change;
- at least one successful two-generation continuation;
- current repository/projection revision;
- independent completion verification;
- candidate-first learning preserved.

## P9.01 result

P9.01 establishes the acceptance contract only.

It does not yet project the repository or execute self-hosting work.

P9.02 must build the repository semantic projection against this contract without weakening it.
