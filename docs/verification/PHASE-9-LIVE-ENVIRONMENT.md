# Phase 9 Live Self-Hosting Environment

**Task:** P9.03 — Construct the live Cosmos self-hosting environment and synchronization/currentness contract  
**Executable reference:** `tools/reference_self_hosting_environment.py`  
**Tests:** `runtime/tests/test_self_hosting_environment.py`

## Environment boundary

The live Phase 9 environment is the **actual Git checkout of the Cosmos repository**.

It is not a fixture, copied graph directory, or Phase-9-specific service.

The environment resource root exposed for repository capabilities is the repository root itself.

## Revision contract

A self-hosting environment is bound to:

- actual Git `HEAD`;
- the P9.02 semantic projection of that revision;
- the projection digest.

Its semantic revision is:

`git:<commit>:<projection-digest>`

## Currentness

Execution may proceed only when:

1. actual Git HEAD equals the projected repository revision; and
2. tracked working-tree state is clean.

A different commit means the projection is stale.

A tracked uncommitted change also means the projection is stale because the working tree no longer matches the committed world represented by the projection.

Both conditions fail closed.

## Synchronization

A clean environment may refresh by rebuilding the deterministic repository projection at the current Git revision.

A dirty tracked worktree may **not** refresh. Its changes must first become authoritative Git state (or be reverted), preventing a derived projection from laundering uncommitted state into durable truth.

When a new clean commit becomes HEAD, the old environment becomes stale and refresh produces a new semantic revision derived from that commit and its projection digest.

## Shared runtime wiring

Self-hosting uses the settled Phase 7 implementation directly:

- `ContextBindingService`;
- `AuthorizationGateway`;
- `ExecutionEngine`;
- `LearningMaintenanceBridge`;
- `CheckpointManager`;
- `RepositoryAdapter`.

`SelfHostingRuntime` is a composition surface over those existing components. It does not implement a private binder, authorization evaluator, execution engine, lifecycle, or repository adapter.

The live repository is registered through the existing `RepositoryAdapter` for the existing bounded actions:

- `repository.read`;
- `repository.write`;
- `repository.branch.create`.

The adapter root is the actual Cosmos checkout and the adapter resource identity is the canonical projected Cosmos repository ref.

## Currentness at runtime boundaries

The environment currentness contract is enforced before:

- self-hosting objective intake;
- context binding;
- execution start from an existing ContextBundle;
- capability-state derivation and authorization;
- every repository adapter effect.

A self-hosting episode is also bound to the environment semantic revision at intake.

Consequences:

- a stale repository/projection blocks a fresh ContextBundle;
- an episode from an older semantic revision cannot derive or reuse authority in a refreshed environment;
- a repository effect cannot execute unless its episode has a ContextBundle bound to the current semantic revision;
- an already-authorized effect still fails closed at the adapter boundary if repository state becomes stale before the effect executes.

This preserves the existing Phase 6 TOCTOU/currentness rule rather than trusting an old authorization receipt.

## Runnable integration proof

P9.03 executes a real bounded `repository.read` of `README.md` through:

1. `ObjectiveRequest` / durable Phase 7 intake;
2. the live P9.02 repository projection;
3. `ContextBindingService`;
4. a derived `CapabilityEnvelope`;
5. `AuthorizationGateway`;
6. `ExecutionEngine`;
7. the registered `RepositoryAdapter`;
8. `PerformedEffect` and adapter evidence;
9. independent completion verification.

The proof changes no repository content. The first material self-modification remains P9.05.

## Projection evidence integrity

Because P9.03 is marked complete in the living roadmap, its completion evidence must also be recoverable from the semantic projection.

The projection regression gate requires every completed Phase 9 Task to have:

- at least one `completion_evidence_ref`;
- a corresponding projected Artifact;
- a `core.verifies` Edge from that evidence Artifact to the completed Task.

This prevents a completed Task from claiming dangling evidence during cold reconstruction.

## Verification

The P9.03 gate proves:

- clean checkout startup succeeds;
- the repository root is the environment root;
- no `fixtures/self_hosting` shadow environment exists;
- revision mismatch fails closed;
- tracked uncommitted changes fail closed;
- dirty state cannot be refreshed into a supposedly current projection;
- a new clean commit refreshes to a new semantic revision;
- the shared Phase 7 components are actually instantiated and connected;
- a repository read executes through the shared binder, authorization, execution, and adapter path;
- stale state gates context binding, execution start, authority derivation, and repository effects;
- completed Phase 9 evidence references resolve in the projection;
- clean refresh is deterministic.
