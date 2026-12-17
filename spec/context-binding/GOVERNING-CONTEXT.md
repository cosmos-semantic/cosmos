# Cosmos Governing Context, Precedence, and Conflict Handling

**Task:** P3.05  
**Status:** Normative Phase 3 context-binding contract

## Purpose

Governing context is semantic state that a Task cannot safely execute without seeing.

It is selected **before optional relevance ranking**.

A binder must never trade away applicable mandatory context merely because another item scores as more relevant.

## Mandatory context classes

An applicable item is mandatory when at least one rule below applies.

### M1 — Explicit governance

Applicable Knowledge reached through:

~~~text
Task/Anchor --core.governed_by--> Knowledge
~~~

is mandatory for its governing scope.

### M2 — Applicable policy/rule/decision explicitly scoped to the Task target

Knowledge with class:
- `policy`
- `rule`
- `decision`

is mandatory when:
1. applicability is `applicable`; and
2. the binding policy declares that class authoritative/governing for the matched scope.

Class alone does not make all policies globally mandatory.

### M3 — Explicit Task constraints

Constraints explicitly present in the Task objective/request envelope are mandatory semantic input.

Examples:
- "Do not deploy production."
- "Read-only."
- "Use the approved budget."

A request-envelope constraint is bound as Task context and traced to the Task/request source; it does not silently become durable Knowledge.

### M4 — Capability semantics required to describe effect boundaries

Relevant Capability records are mandatory when the Actor must know:
- allowed effects;
- denied effects;
- approval-required effects;
- resource scope;
- evidence obligations.

Phase 3 exposes these semantics. Phase 6/7 enforce them.

### M5 — Mandatory unresolved conflict

If two applicable governing assertions conflict, the conflict itself becomes mandatory context.

Both authoritative assertions (or the minimum evidence necessary to identify them) must be surfaced.

### M6 — Required authority/source qualification

When using an external or derived item would otherwise mislead the Actor about source authority, the authority/provenance qualification needed to interpret it is mandatory.

## Mandatory classification result

~~~text
MandatoryResult
- candidate_ref
- mandatory: true | false | unresolved
- mandatory_reason
- governing_path
- authority_basis
- conflict_group_ref: optional
~~~

## Precedence dimensions

Precedence does not mean "silently delete lower precedence."

It determines how the binder labels and presents context.

### 1. Mandatory over optional

Mandatory applicable context is selected before all optional items.

Optional ranking cannot evict it.

### 2. Canonical source over derivative representation

When both authoritative source and derived summary/index carry the same semantic fact:

- authoritative source/context wins;
- derived representation may be omitted or included only as an aid;
- derived representation never replaces the source where authority is materially relevant.

### 3. Cosmos authority versus external authority

There is no universal rule that Cosmos authority always beats external authority.

The authority class answers **who owns the assertion**.

If an external system is authoritative for the operational fact, the external-authoritative record wins for that fact.

If Cosmos is authoritative for a Cosmos policy/decision, the Cosmos-authoritative record wins for that policy/decision.

Conflicts across authority domains must be surfaced rather than globally prioritized by class.

### 4. Current versus stale/superseded

For active governance:
- applicable `active` Knowledge outranks historical `stale` / `superseded` Knowledge;
- stale/superseded items do not govern merely because they were once authoritative;
- stale/superseded items may bind as `history` or conflict evidence.

Phase 4 owns how those lifecycle states were reached.

### 5. Explicit governance versus weak reference proximity

A direct `core.governed_by` path has greater mandatory significance than:
- `core.references`;
- shared containment;
- lexical similarity;
- prior incidental use.

Weak proximity cannot displace explicit governance.

## Conflict model

A **binding conflict** exists when two or more applicable candidates make incompatible assertions relevant to the same Task/use role.

Conflict evidence can arise from:
- `core.contradicts`;
- overlapping active governing Knowledge with incompatible statements;
- an explicit governing Edge pointing to stale/superseded Knowledge while newer active Knowledge appears to supersede it;
- authority-source disagreement that cannot be resolved from current semantics.

## ConflictGroup

Logical Phase 3 diagnostic:

~~~text
ConflictGroup
- conflict_id
- task_ref
- member_refs[]
- conflict_kind
- scope_refs[]
- authority_summary
- lifecycle_summary
- status: unresolved | precedence_clear
- reason
~~~

This is binding diagnostic state, not a new canonical Phase 2 primitive.

## Precedence-clear conflict

A conflict may be safely labeled precedence-clear when existing semantic state already determines that one item is non-governing.

Example:
- Decision A lifecycle = superseded
- Decision B lifecycle = active
- B --core.supersedes--> A

For a current Task:
- B may be mandatory governing context;
- A is optional/history unless needed to explain the change.

The binder did not perform the supersession. It merely used the represented state.

## Unresolved conflict

If conflicting applicable governing items both remain current/authoritative with no semantic precedence:

- classify conflict `unresolved`;
- select all minimum necessary conflicting governing records;
- bind the unresolved-conflict diagnostic;
- return `success_with_unresolved_context` if execution is permitted to continue;
- or fail closed if BindingPolicy marks that conflict class blocking.

The binder must not decide which assertion is "right" through arbitrary ranking.

## Budget behavior

### Mandatory fits

Reserve mandatory context first. Optional selection receives the remaining budget.

### Mandatory exceeds budget

Return:

`failed_mandatory_over_budget`

or invoke an explicitly versioned, lossless mandatory-context representation strategy that preserves all governing semantics and source traceability.

The reference Phase 3 binder will fail rather than summarize away mandatory semantics.

### Conflict budget

Unresolved governing conflict members are mandatory.

They cannot be dropped to make room for optional context.

## Task objective versus Knowledge conflict

User/Task instructions may conflict with governing policy/capability semantics.

Phase 3 must expose both:
- requested objective/constraint;
- applicable governing constraint.

It does not decide technical authorization. Phase 6/7 enforce the effect boundary.

## Mandatory context ordering

Semantic bundle order:

1. Task objective / explicit constraints
2. governing Knowledge
3. unresolved governing conflicts
4. Capability/effect-boundary semantics
5. required authority/source qualifications
6. selected optional context by P3.06 order

This is a render-neutral semantic ordering convention.

## Failure prevention

This contract prevents:

- BF-02 mandatory omission;
- BF-04 wrong-authority binding;
- BF-05 stale/superseded governing use;
- BF-06 conflict suppression;
- BF-09 budget-induced mandatory loss.

## Verification examples

### Security policy

Authentication subsystem is governed by active Security Policy.

Result: Security Policy is mandatory, regardless of optional ranking score.

### Old decision

Old Decision is superseded by active New Decision.

Result: New Decision governs; Old Decision may bind as history, not active governance.

### Two active contradictory rules

Both are applicable with no represented resolution.

Result: both bind as mandatory conflict context; unresolved status is surfaced.

### External operational fact versus Cosmos policy

CRM pipeline snapshot is externally authoritative for pipeline state; Finance Policy is Cosmos-authoritative for forecast rules.

Both may be mandatory for different semantic roles. Authority class does not cause one to overwrite the other.

## Verification gates

**PASS:** applicable mandatory context is selected before optional ranking and cannot be silently dropped for budget.

**PASS:** unresolved conflicts remain visible and are never arbitrarily resolved by relevance score.

**PASS:** lifecycle transition and contradiction resolution mechanics remain owned by Phase 4.

## Conclusion

Governing-context precedence is fixed.

Next: **P3.06 — Define relevance, ranking, and minimum-sufficient selection**.
