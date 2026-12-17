# Cosmos Capability Scope and Constraints

**Task:** P6.03  
**Status:** Normative Phase 6 authority contract

## Purpose

A Capability grants authority over specific effects and resources.

Tool access alone is not authority.

## Action namespace

Actions are namespaced effect identifiers.

Examples:

- `filesystem.read`
- `filesystem.write`
- `filesystem.create`
- `filesystem.delete`
- `repository.read`
- `repository.write`
- `repository.branch.create`
- `repository.pull_request.create`
- `repository.merge`
- `network.request`
- `tool.invoke`
- `deployment.execute`
- `knowledge.modify`

Action identity is exact unless a declared hierarchy/profile defines containment.

## Action containment

Reference containment is conservative.

Examples:
- `repository.write` does not imply `repository.merge`;
- `filesystem.write` does not imply `filesystem.delete`;
- `network.request` does not imply unrestricted credential use.

Broader action wildcards/prefix grants are allowed only when explicitly represented by policy.

No implicit action widening.

## ResourceRef matching

A Capability resource may be:

- CosmosRef;
- ExternalLocator;
- declared resource pattern/profile.

Authorization compares the AttemptedEffect resource to the Capability resources under a declared matcher.

## Resource hierarchy

A resource may define child scope.

Examples:
- repository → branch/path;
- filesystem directory → descendant path;
- host/domain → endpoint;
- database → schema/table;
- external system → account/object.

Containment must be explicit in the resource profile.

A parent resource does not automatically include all possible administrative/global resources unless profile says so.

## Resource normalization

Before matching:
- resolve canonical CosmosRef where available;
- normalize locator according to resource profile;
- reject ambiguous traversal/symlink/alias forms where relevant;
- preserve authority/source identity.

Different textual locators that resolve to the same canonical resource may match only through trusted normalization.

## Operation distinctions

Read/write/create/delete/execute are semantically separate.

Reference rule:

~~~text
read ≠ write ≠ create ≠ delete ≠ execute
~~~

A Capability may include several actions, but one must not be inferred from another.

## Parameter constraints

Capability constraints may restrict effect parameters.

Examples:

~~~text
network.request:
  methods: [GET]
  domains: [api.example.com]

repository.write:
  branches: [feature/*]
  paths: [src/**]
  max_files: 20

filesystem.write:
  roots: [/workspace/project-a]
  max_bytes: 10000000

tool.invoke:
  tool_ids: [test.runner]
  arguments:
    mode: [check]
~~~

Exact constraint vocabulary is effect-profile specific.

Unknown constraint semantics fail closed for that constrained effect.

## Constraint evaluation

All applicable constraints must be satisfied.

Reference behavior:
- allow constraints are intersected;
- narrower constraints survive;
- attempted parameter outside intersection → deny.

A model cannot request a broader value than the envelope permits.

## Task / Session / MaintenanceRun scope

Capabilities may be scoped to:

- Task;
- Session;
- MaintenanceRun;
- project/environment scope;
- explicit time window.

If a Capability declares a context scope, the AttemptedEffect must match it.

A Task-specific Capability is invalid in another Task even for the same Actor.

## Temporal scope

Capability may declare:

- valid_from;
- valid_until.

Reference rules:
- before valid_from → deny;
- at/after valid_until → deny;
- missing current-time evidence when time validity is required → unresolved/non-executable.

## Resource out of scope

If the AttemptedEffect resource is outside every applicable allowed resource:

`deny: resource_out_of_scope`

The evaluator must not broaden scope based on semantic similarity.

## Unknown resource

If the resource cannot be identified sufficiently to evaluate scope:

`unresolved`

It is not safe to assume the nearest parent/wildcard.

## External source resources

External systems may remain authoritative.

A Capability to write an external resource authorizes only that effect; it does not transfer source authority into Cosmos.

## Credential reference constraint

A Capability may require a credential reference/profile.

Matching the credential reference means:
- the requested effect is permitted to use that credential under policy;

not:
- possession of the credential itself created the permission.

## Effective scope result

Authorization produces the effective intersection:

~~~text
EffectiveScope
- action
- resource_refs/pattern
- context scope
- temporal scope
- parameter constraints
- evidence obligations
~~~

Runtime receives this effective scope in the Capability Envelope.

## Verification

**PASS:** authority is bound to actions/resources rather than tool names.

**PASS:** write does not imply delete/merge/execute.

**PASS:** resource A authority does not silently extend to resource B.

**PASS:** constraints only narrow authority.

**PASS:** unknown resources/constraint semantics fail closed.

Next: **P6.04 — Define capability composition, precedence, and default-deny evaluation**.
