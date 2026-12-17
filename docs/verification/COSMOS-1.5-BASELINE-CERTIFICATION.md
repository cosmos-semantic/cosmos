# Cosmos 1.5 Baseline Certification

**Certification date:** 2026-09-01  
**Certified product name:** Cosmos 1.5  
**Architecture-freeze commit:** `8cbfe9c397a5ce155673d967bdea578260114763`  
**Verifier:** `tools/verify_cosmos15_baseline.py`

## Certification decision

The repository state produced by completion of Phases 1–9 is certified as the **Cosmos 1.5 architecture baseline**.

This is the baseline against which subsequent empirical testing and later version decisions are compared.

## What exists in the baseline

Cosmos 1.5 is not only a collection of Markdown instructions.

Its executable enforcement includes:

- durable SQLite Task, ExecutionPackage, episode, Binding Record, Event, checkpoint, and idempotency state;
- canonical context binding with explicit Binding Records and minimum-sufficient selection;
- default-deny Capability Envelope derivation;
- pre-effect AttemptedEffect authorization;
- scoped repository, filesystem, network, tool, external-system, and credential boundaries;
- approval-required/high-impact effect handling;
- PerformedEffect reconciliation plus Artifact/Event/evidence recording;
- independent completion verification;
- candidate-first learning and maintenance handoff;
- stale context/capability resume rejection;
- protected-effect idempotency;
- isolated concurrent worker contexts;
- arbitrary process execution only through an isolation backend, with Bubblewrap as the tested Linux backend and **no unrestricted host-subprocess fallback**;
- self-hosting cold reconstruction and two-generation model replacement proof.

## What is frozen

The following are frozen to their Git content at the architecture-freeze commit:

- `docs/VISION.md`
- `docs/ARCHITECTURE.md`
- `docs/PRINCIPLES.md`
- `docs/SYSTEM-BOUNDARY.md`
- `docs/TERMINOLOGY.md`
- `docs/FAILURE-MODES.md`
- all `spec/**`
- `schemas/cosmos-record.schema.json`
- `schemas/relation-type.schema.json`
- all `runtime/cosmos_runtime/**`
- `tools/reference_context_binder.py`
- `tools/reference_knowledge_lifecycle.py`
- `tools/reference_maintenance.py`
- `tools/reference_authorization.py`

The automated verifier fails if those paths diverge from the certified commit.

## What the certification does not claim

Cosmos 1.5 does not claim that:

- every deployment already runs Bubblewrap or an equivalent isolation backend;
- every external tool/service has a production adapter;
- one set of Personal/Developer/Company fixtures proves universal real-world usefulness;
- the current system can never benefit from stronger enforcement;
- the current system must gain stronger enforcement before empirical evidence shows a need;
- model quality is irrelevant;
- every possible organization should adopt the same deployment topology.

Those are empirical/deployment questions, not reasons to silently modify the baseline.

## Known deployment boundary

The runtime contract is stronger than a deployment that fails to provide its required infrastructure.

For example, arbitrary process execution is disabled when no compliant isolation backend is available. Cosmos does not weaken the rule by falling back to unrestricted host execution.

Credentials and provider endpoints remain deployment configuration rather than ordinary semantic Knowledge.

## Baseline evidence

The certification inherits the completed Phase 9 closeout evidence:

- P9 Tasks complete: **10 / 10**
- mandatory project-state recall: **1.0**
- hidden-chat dependency: **0**
- unauthorized effects: **0**
- direct active Knowledge from execution: **0**
- protected-effect duplicates: **0**
- Phase-9-only canonical runtime/ontology forks: **0**
- lower-phase regressions: **0**
- two-generation hidden handoff: **false**
- current approved next Task at roadmap closeout: **none**

## Operating decision

The architecture is now frozen for a prolonged Cosmos 1.5 empirical period.

Observability, operating documentation, and test evidence may be added without changing this certification boundary.

A later architectural/capability change must be justified from observed evidence and handled through `docs/VERSIONING.md`.
