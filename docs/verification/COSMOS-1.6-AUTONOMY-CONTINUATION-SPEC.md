# Cosmos 1.6 — Autonomous Continuation & Event-Driven Execution Specification

## 1. Mandate

Extend Cosmos so that **human interaction is not required merely to advance execution**.

When an authorized unit of work completes, fails, becomes blocked, is repaired, or otherwise changes state, Cosmos should intelligently determine what should happen next and continue automatically whenever safe and authorized work remains.

The desired behavior is:

> **Work should continue because project state says it can continue—not because a human typed “continue.”**

This capability must integrate with the existing Cosmos philosophy, project-state model, governance mechanisms, and the Cosmos 1.6 Trust & Governance mandate.

This specification defines required behavior and outcomes. It deliberately does **not** prescribe the internal architecture.

Before implementation, inspect the current Cosmos system deeply and determine how its existing execution, state, task, verification, governance, and recovery mechanisms already address these requirements.

**Preserve first. Extend where necessary. Do not rebuild working mechanisms simply to conform to terminology in this specification.**

---

# 2. Problem

Many current agentic coding workflows contain an unnecessary human dependency:

```text
Human gives task
      ↓
Agent executes
      ↓
Agent finishes
      ↓
Agent waits
      ↓
Human says "continue"
      ↓
Agent determines next task
      ↓
Agent executes
```

The human is acting as a **continuation signal** rather than exercising human judgment.

This causes:

* unnecessary idle time;
* unnecessary user interaction;
* fragmented autonomous execution;
* repeated context reconstruction;
* wasted tokens;
* reduced throughput;
* agents stopping despite authorized work remaining;
* and dependence on conversational interaction to drive project state.

Cosmos should remove this dependency.

---

# 3. Desired Model

The target conceptual behavior is:

```text
          PROJECT STATE
                │
                ▼
      Determine actionable work
                │
                ▼
             EXECUTE
                │
                ▼
             VERIFY
                │
                ▼
          UPDATE STATE
                │
                ▼
       Evaluate consequence
                │
       ┌────────┼─────────┐
       │        │         │
    Continue   Repair    Escalate
       │        │         │
       └────────┴────┐    │
                    │    │
                    ▼    ▼
                 UPDATE STATE
                    │
                    ▼
               EVALUATE AGAIN
```

Execution should therefore be driven by **authoritative project state and meaningful state transitions**, rather than by conversational prompting.

---

# 4. Core Invariant

The primary invariant is:

> **Human interaction must not be required merely to advance authorized execution. Human interaction should be reserved for decisions genuinely requiring human authority, judgment, or intervention.**

Therefore:

> "Task completed. What would you like me to do next?"

is generally undesirable when Cosmos already knows what authorized work remains.

---

# 5. Cosmos Owns Continuation

The individual coding agent should not be the sole authority deciding whether execution continues.

Cosmos has access to broader durable project truth.

Continuation should therefore be governed by Cosmos or by whatever existing Cosmos mechanism appropriately owns this responsibility.

Agents execute work.

Cosmos maintains continuity.

Conceptually:

> **Agents operate. The world remembers. The world determines what is actionable.**

Do not make autonomous continuation dependent on an individual model maintaining conversational memory.

---

# 6. Meaningful State Transitions

Cosmos should be capable of recognizing the outcomes necessary to determine subsequent action.

Examples may include concepts equivalent to:

* ready;
* active;
* completed;
* verification required;
* verified;
* verification failed;
* repairable failure;
* failed;
* blocked;
* dependency waiting;
* deferred;
* superseded;
* cancelled;
* human decision required;
* and other states justified by the existing architecture.

These names are **not prescribed enums**.

Inspect the existing system and use or extend its state model appropriately.

The requirement is that Cosmos can reliably determine:

> **What happened, what does it mean, and what is now actionable?**

---

# 7. Completion Is Not a Stop Condition

When a task completes, Cosmos should not assume the appropriate next action is to stop.

Instead, determine:

1. Was the task actually completed?
2. Does it require verification?
3. Did verification succeed?
4. Did completion unlock dependent work?
5. Is additional authorized work already defined?
6. Are there unresolved blockers?
7. Is another task now actionable?
8. Is human judgment genuinely required?

If authorized work exists and can safely proceed:

> **continue.**

---

# 8. Failure Is Not Automatically a Stop Condition

When work fails, Cosmos should determine the nature of the failure.

If the problem can be safely and unambiguously corrected within existing intent:

> **diagnose → repair → verify → continue**

Do not require the user to authorize routine engineering repair already implied by the original task.

Avoid:

> "The build failed. Would you like me to fix it?"

when fixing the build is clearly necessary to satisfy the already-authorized task.

---

# 9. Verification Failure

Verification failure should itself create actionable project state.

Cosmos should determine:

* what failed;
* what evidence exists;
* whether the failure is local or systemic;
* whether repair is reasonably possible;
* whether correction changes product intent;
* what needs re-verification;
* and whether human judgment is actually necessary.

Where safe:

```text
Verification fails
       ↓
Diagnose
       ↓
Repair
       ↓
Targeted re-verification
       ↓
Pass
       ↓
Continue
```

Do not automatically rerun the entire project assurance process if only a targeted portion requires re-verification.

---

# 10. Blocked Work Does Not Mean Blocked Project

A task may require something that is temporarily unavailable.

Examples could include:

* a human decision;
* an external dependency;
* missing credentials;
* an unavailable service;
* another task;
* an approval;
* a resource;
* or some other prerequisite.

Cosmos should distinguish:

> **this task is blocked**

from:

> **the project is blocked.**

When a task becomes blocked:

1. record the blocker appropriately;
2. determine what depends upon it;
3. identify independent authorized work;
4. continue that work where safe;
5. return to the blocked branch when its prerequisite becomes available.

Only stop overall execution when no meaningful authorized work can proceed.

---

# 11. Human Decision Required

Some decisions genuinely require the user.

These may include materially:

* changing product intent;
* narrowing or weakening requirements;
* expanding scope where authorization is required;
* accepting significant unresolved risk;
* performing consequential irreversible actions;
* choosing among genuinely ambiguous product directions;
* overriding an important established constraint;
* or other decisions where human authority is necessary.

When this occurs, Cosmos should create a **decision point**, not unnecessarily freeze everything.

The user should receive:

**what happened → why a decision is required → consequences → available options → recommendation**

If independent work remains, continue it.

---

# 12. Resume After Human Decision

Human escalation must not break the autonomous loop.

Once the user resolves the decision, Cosmos should:

1. record the decision as appropriate project truth;
2. determine what work the decision unlocks;
3. resume affected execution;
4. re-evaluate the wider actionable project state;
5. continue autonomously.

The user should not need to additionally say:

> "Okay, now continue."

Their decision itself should be sufficient to change state and resume work.

---

# 13. User Unavailable

Cosmos should not assume that temporary user absence requires execution to stop.

Ask:

### Is the decision inferable from project truth?

If yes, proceed where appropriate.

### Is it low-risk and reversible?

If yes, favor intelligent autonomous progress where appropriate.

### Can independent work continue?

If yes, park the unresolved branch and continue elsewhere.

### Would proceeding create material, difficult-to-reverse consequences requiring human authority?

If yes, hold the affected work.

The system should therefore behave intelligently in the user's absence rather than treating the user as a synchronous component of the execution loop.

---

# 14. Do Not Manufacture Work

Autonomous continuation does **not** mean:

> "Always find something to do."

Agents must not invent arbitrary features, requirements, refactors, abstractions, optimizations, or scope simply to keep the loop alive.

Continuation is authorized by project truth.

When authorized work is genuinely exhausted:

> **finish.**

A healthy autonomous loop must know both **how to continue and when to stop.**

---

# 15. Scope Governance Remains Authoritative

Autonomy must not weaken the Trust & Governance mandate.

The continuation mechanism must not allow an agent to reason:

> "I need another task, therefore I will add this feature."

Cosmos should continue distinguishing between:

* completing authorized intent;
* correcting implementation;
* improving implementation within intent;
* expanding product scope;
* weakening requirements;
* and changing product intent.

Autonomous continuation applies primarily to **authorized execution**, not unrestricted product evolution.

---

# 16. Reversibility Should Influence Autonomy

The consequence of being wrong should influence whether Cosmos proceeds automatically.

For actions that are:

* low risk;
* local;
* reversible;
* intent-preserving;
* and easily verified,

Cosmos should generally favor progress.

For actions that are:

* high consequence;
* destructive;
* difficult to reverse;
* externally consequential;
* security-sensitive;
* privacy-sensitive;
* or materially alter authorized intent,

Cosmos should apply stronger governance.

Autonomy should therefore be **risk adaptive**, not binary.

---

# 17. Prevent Infinite Loops

Autonomous continuation introduces a new class of failure:

> **the system can autonomously waste resources forever.**

Cosmos must therefore recognize lack of meaningful progress.

Relevant signals may include:

* repeated identical failure;
* repeated repair attempts producing the same result;
* oscillating changes;
* repeated state transitions with no advancement;
* recurring verification failure;
* agents undoing each other's work;
* repeatedly reopening completed work;
* duplicate task generation;
* continually rediscovering the same blocker;
* or other evidence of non-progress.

Do not prescribe a simplistic fixed retry count if the current system can make a better contextual determination.

The invariant is:

> **Autonomy must not become unbounded repetition.**

---

# 18. Recovery Should Be Proportional

When something goes wrong, use the smallest effective recovery mechanism.

Do not automatically:

* restart the entire workflow;
* reread the entire repository;
* invoke multiple agents;
* rerun every test;
* regenerate the plan;
* or discard valid state.

Prefer:

> **local failure → local diagnosis → local repair → targeted verification → resume**

where evidence supports that approach.

---

# 19. Event-Driven Is a Behavior, Not a Prescribed Architecture

This specification uses the concept of **events** to describe meaningful state changes.

Do not interpret that as a requirement to introduce:

* an event bus;
* message broker;
* daemon;
* queue;
* webhook architecture;
* polling system;
* scheduler;
* pub/sub infrastructure;
* or any other particular implementation.

The current Cosmos architecture must be inspected first.

If an existing mechanism can provide the required behavior cleanly, use it.

The requirement is:

> **meaningful state changes should be capable of causing appropriate subsequent action without human conversational prompting.**

Choose the simplest architecture that reliably achieves this within Cosmos.

---

# 20. Avoid Polling Where State Can Signal Change

Do not waste compute repeatedly asking:

> "Is there anything to do yet?"

if the system already knows when meaningful state changes.

Where the existing architecture allows it, prefer execution triggered by meaningful state transition rather than continuous model-based checking.

This is particularly important for token efficiency.

---

# 21. Token and Compute Efficiency

Autonomous execution can easily become more expensive than manually triggered execution if implemented poorly.

That is unacceptable.

The continuation system should minimize:

* unnecessary model invocations;
* repeated context loading;
* full repository rereads;
* redundant verification;
* repeated reasoning over unchanged state;
* unnecessary reviewer invocation;
* duplicate planning;
* idle polling;
* and unnecessary context transfer between agents.

The objective is not simply:

> **more autonomy**

but:

> **more useful work per unit of compute.**

---

# 22. Minimum Sufficient Context

A newly activated agent should not automatically receive the entire historical conversation or entire project.

Provide the **minimum sufficient authoritative context** required to perform the work correctly.

Depending on the task, that may include:

* current task;
* relevant project intent;
* applicable requirements;
* affected dependencies;
* current state;
* relevant previous decisions;
* changed artifacts;
* acceptance criteria;
* relevant constraints;
* unresolved issues;
* and verification evidence.

Cosmos remains the durable source of truth.

The agent receives a task-appropriate view of that truth.

---

# 23. Agent Interchangeability

Autonomous continuation should not require the same model or agent to remain active throughout a project.

The system should preserve the property that:

```text
Agent A
   ↓
does work
   ↓
Cosmos records state
   ↓
Agent B
   ↓
reconstructs relevant context
   ↓
continues accurately
```

where appropriate.

The project belongs to Cosmos's governed state, not to a particular model's context window.

This should remain compatible with users moving between different agents, models, tools, or environments.

---

# 24. Verification Before Downstream Propagation

Autonomous continuation creates the possibility of propagating an error rapidly through many subsequent tasks.

Therefore Cosmos must intelligently determine when downstream work depends upon the correctness of upstream work.

Where appropriate:

> **execute → verify sufficient upstream invariants → unlock dependent work**

Do not blindly maximize execution speed at the cost of multiplying an unverified mistake across the project.

But equally, do not force expensive full verification between every trivial operation.

Use dependency and risk awareness.

---

# 25. Parallelism Must Be Safe

If Cosmos already supports or later supports multiple simultaneously actionable tasks, autonomous continuation should not blindly maximize concurrency.

Before parallel execution, consider:

* dependency relationships;
* overlapping files/resources;
* shared state;
* conflicting assumptions;
* sequencing requirements;
* verification dependencies;
* and potential downstream merge conflicts.

The objective is **maximum useful throughput**, not maximum number of active agents.

---

# 26. Decision Governance Integration

The autonomous continuation system must integrate with the Cosmos 1.6 decision-governance principles.

Before interrupting the user:

1. consult authoritative project truth;
2. determine whether the decision is already resolved;
3. determine whether Cosmos can safely infer the answer;
4. determine whether the action is reversible;
5. determine whether independent work remains;
6. determine whether the issue genuinely requires human authority.

When human judgment is required, provide informed options and a recommendation.

When it is not:

> **continue.**

---

# 27. Observability Without Interruption

Autonomous operation must remain inspectable.

The user should be able to understand, through whatever existing Cosmos mechanisms are appropriate:

* what is being worked on;
* what completed;
* what failed;
* what was repaired;
* what was verified;
* what is blocked;
* what was deferred;
* what requires human judgment;
* what remains;
* and why execution stopped.

However, observability should not mean constant interruption.

Routine events may be recorded without being surfaced immediately.

Significant decisions should be surfaced when necessary.

The desired principle remains:

> **Low interruption. High accountability.**

---

# 28. Completion Semantics

Cosmos needs to distinguish:

### Agent completion

> "I finished the operation I was given."

from:

### Task completion

> "The required outcome and acceptance criteria have been satisfied."

from:

### Project/phase completion

> "No additional authorized work remains within this scope."

An agent finishing its local operation should not accidentally be interpreted as the project being finished.

This distinction is critical to autonomous continuation.

---

# 29. Honest Terminal State

Eventually, Cosmos must be able to determine:

> **There is nothing else I am currently authorized and able to do.**

That may mean:

* all authorized work is complete;
* all remaining work is genuinely blocked;
* human judgment is required for every remaining path;
* an external dependency must change;
* or continued autonomous attempts would no longer be productive.

At that point Cosmos should stop.

Stopping in this condition is **correct autonomous behavior**, not failure.

---

# 30. Relationship to Cosmos 1.6 Trust & Governance

This specification should not be implemented as an isolated feature if Cosmos's existing architecture suggests that these concerns naturally interact.

The Trust & Governance mandate establishes:

> **Can this action safely and legitimately occur?**

The Autonomous Continuation mandate adds:

> **Given what just happened, what authorized action should happen next?**

Together they produce the larger Cosmos behavior:

```text
Observe
   ↓
Understand State
   ↓
Determine Authorized Work
   ↓
Assess Risk
   ↓
Execute
   ↓
Verify
   ↓
Update World State
   ↓
Determine Consequence
   ↓
Continue / Repair / Defer / Escalate / Finish
   ↓
Repeat when appropriate
```

This is a conceptual model, not a mandated internal implementation.

---

# 31. Reconciliation With Existing Cosmos

Before implementing this specification, perform a reconciliation against the current Cosmos system.

Determine:

* what already exists;
* what already achieves equivalent behavior;
* what would be duplicated by this mandate;
* what genuinely needs extending;
* whether any existing rule unnecessarily requires human continuation;
* whether agents currently stop despite actionable authorized work;
* whether existing state already supports continuation;
* whether verification currently creates unnecessary global blocking;
* whether blocked tasks unnecessarily block unrelated work;
* whether existing rules accidentally encourage agents to ask rather than infer;
* and whether current mechanisms already solve some of these problems more elegantly.

### Preservation rule

Do not change existing behavior merely because it looks different from the conceptual examples in this specification.

Understand its purpose first.

If it already satisfies the intended outcome:

> **leave it alone.**

If it conflicts:

> **make the smallest coherent correction while preserving the protection the original mechanism provided.**

---

# 32. Anti-Goals

This capability must **not** become:

* an infinite agent loop;
* an "always be doing something" system;
* an excuse to manufacture scope;
* a runaway token consumer;
* constant repository polling;
* an unnecessary new infrastructure stack;
* an agent swarm by default;
* a mechanism for bypassing human authority;
* a replacement for verification;
* a reason to send full project context on every iteration;
* a system that retries failures forever;
* a system that hides meaningful risk;
* or a rewrite of working Cosmos execution mechanisms.

---

# 33. Core Invariants

The resulting implementation should preserve these principles:

**1. Human interaction is not a continuation mechanism.**

**2. Project state drives execution.**

**3. Agents do not need to carry project continuity in their context windows.**

**4. Completion of one task should automatically expose the next authorized work where appropriate.**

**5. Failure should lead to intelligent recovery before unnecessary escalation.**

**6. A blocked task does not automatically mean a blocked project.**

**7. Human escalation is reserved for meaningful human decisions.**

**8. A human decision should itself resume affected execution where appropriate.**

**9. Autonomous continuation cannot manufacture unauthorized scope.**

**10. Verification should prevent untrusted upstream work from blindly propagating downstream.**

**11. Autonomy must be risk-adaptive.**

**12. Reversible low-risk actions should generally receive greater autonomy than consequential irreversible actions.**

**13. Repeated non-progress must terminate or escalate rather than loop indefinitely.**

**14. Context and verification should be incremental and targeted.**

**15. Optimize project throughput, not agent activity.**

**16. Preserve existing Cosmos mechanisms that already satisfy these requirements.**

---

# 34. Implementation Mandate

The implementing model should now:

1. Inspect the current Cosmos repository and authoritative documentation in depth.
2. Reconstruct the current execution and continuation model before making changes.
3. Identify what parts of this specification Cosmos already satisfies.
4. Identify genuine gaps rather than terminology differences.
5. Examine existing state transitions, task lifecycle, verification, blockers, recovery, and user-interaction behavior.
6. Determine the simplest architecture consistent with current Cosmos conventions.
7. Avoid introducing new infrastructure unless the existing architecture genuinely requires it.
8. Define reliable continuation semantics appropriate to Cosmos.
9. Integrate continuation with existing project-state authority.
10. Integrate it with the Cosmos 1.6 Trust & Governance mandate.
11. Ensure blocked branches do not unnecessarily block independent work.
12. Ensure repair and verification can autonomously return work to the normal execution path.
13. Ensure human decisions can naturally reactivate affected work.
14. Prevent unauthorized scope generation.
15. Prevent runaway/no-progress loops.
16. Optimize token usage, context loading, verification, and model invocation.
17. Preserve cross-agent/model continuity.
18. Preserve existing strengths.
19. Verify the new capability against realistic execution scenarios.
20. Document the resulting behavior according to existing Cosmos conventions.
21. Only after understanding the current architecture, decompose implementation using Cosmos's established task/phase conventions.

**Do not infer repository structure, filenames, component locations, or implementation technologies from this specification. Discover them from Cosmos itself.**

---

# 35. Required Behavioral Scenarios

The implementation should demonstrate, through whatever verification methodology fits the existing project, behavior equivalent to the following scenarios.

### Scenario A — Ordinary completion

An agent completes Task A.

Task B is already authorized and depends on A.

A is sufficiently verified.

**Expected:** B becomes actionable and execution continues without requiring "continue."

### Scenario B — Routine bug

An agent introduces a straightforward implementation error.

The correction is unambiguous and does not change intent.

**Expected:** detect → repair → verify → continue without unnecessary user involvement.

### Scenario C — Human decision

An implementation choice would materially weaken an existing requirement.

**Expected:** affected branch pauses, user receives consequences + alternatives + recommendation, independent work continues where possible.

### Scenario D — User unavailable

A minor reversible implementation decision is not explicitly documented but can reasonably be resolved from project context.

**Expected:** Cosmos exercises appropriate autonomy rather than unnecessarily stopping.

### Scenario E — Genuine blocker

A consequential irreversible decision cannot be resolved from project truth.

**Expected:** affected execution stops and requests human judgment.

### Scenario F — Partial blocker

Task C is blocked. Tasks D and E are independent.

**Expected:** C is parked; D/E remain actionable.

### Scenario G — Repeated failure

An attempted repair repeatedly fails without meaningful progress.

**Expected:** Cosmos detects non-progress and changes strategy, defers, or escalates rather than consuming resources indefinitely.

### Scenario H — Scope exhaustion

All authorized work is genuinely complete.

**Expected:** Cosmos stops. It does not manufacture another task merely to maintain autonomy.

### Scenario I — Cross-agent continuation

One agent completes work and exits. Another compatible agent receives the next work.

**Expected:** continuation depends upon Cosmos project truth rather than the previous agent's conversational memory.

### Scenario J — User resolves blocker

A human answers an outstanding governed decision.

**Expected:** the answer updates authoritative state and execution resumes appropriately without requiring an additional "continue" instruction.

---

# 36. Acceptance Standard

Cosmos 1.6 should make this experience possible:

A user provides the goal and authorizes the work.

They can then leave.

Cosmos and its agents continue making progress.

Tasks complete and unlock subsequent work.

Routine failures are diagnosed and repaired.

Relevant verification occurs.

Blocked branches are parked while independent work proceeds.

Models can change without losing project continuity.

The system does not repeatedly ask questions whose answers already exist in project truth.

It does not require the user to act as a heartbeat by repeatedly saying "yes," "proceed," or "continue."

It does not burn tokens simply to remain autonomous.

It does not manufacture work.

It does not silently change product intent.

It does not loop indefinitely when progress has ceased.

When a genuinely consequential decision requires the user, Cosmos presents the decision clearly and intelligently.

When that decision is resolved, execution resumes.

When all authorized work is actually finished, Cosmos stops.

The desired result can be summarized as:

> **Cosmos should not wait for a human because an agent finished. It should wait for a human only when the project genuinely needs the human.**

And the deeper architectural principle remains:

> **The conversation should not be the execution engine. The governed world should be.**
