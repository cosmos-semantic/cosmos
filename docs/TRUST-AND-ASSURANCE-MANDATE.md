# Cosmos 1.6 — Trust, Governance & Software Assurance Mandate

**Version:** 1.0  
**Effective:** Cosmos 1.6  
**Status:** Approved Canonical Operating Policy  
**Applies to:** All human operators, model agents, external harnesses, and runtime environments  

---

## 1. Purpose

Cosmos 1.6 strengthens an idea that is already implicit in Cosmos:

> **Maximize agent intelligence and autonomy while providing the minimum necessary governance required to preserve intent, quality, safety, and project integrity.**

This is a **clarification and strengthening of Cosmos's operating philosophy**, not permission to redesign working parts of the system.

Before implementing anything, inspect and understand the current Cosmos implementation, documentation, rules, governance mechanisms, project-state system, existing verification mechanisms, and established conventions.

**Preservation is the default.**

Do not replace, weaken, reorganize, or reinterpret mechanisms merely because this mandate uses different terminology. Change existing behavior only where there is clear evidence that:

1. a requirement below is genuinely missing;
2. current behavior contradicts the clarified intent;
3. current behavior creates unnecessary rigidity, interruption, cost, or risk; or
4. an existing capability can be extended without damaging what already works.

If existing Cosmos behavior already satisfies a requirement well, **preserve it**.

The implementation architecture, locations, abstractions, and mechanisms should be determined from the actual repository and current system state rather than prescribed here.

---

## 2. The Problem Cosmos 1.6 Is Solving

AI programming is making software creation accessible to people who cannot necessarily inspect or evaluate source code themselves.

That is not a reason to restrict AI programming.

It creates a different requirement:

> **The environment surrounding the programmer must provide the trust mechanisms that previously depended upon an experienced human developer inspecting the work.**

A user should not have to understand every implementation detail to obtain trustworthy software.

Cosmos should therefore help answer questions such as:

* Does it work?
* Does it still do what was originally intended?
* Did this change break something?
* Is it introducing a security vulnerability?
* Is user data being handled safely?
* Has the implementation silently narrowed a requirement?
* Has an agent changed scope?
* Is a dependency or configuration introducing material risk?
* Is an agent asking the user something Cosmos already knows?
* Is an agent unnecessarily blocking progress?
* Did the user approve something without being informed of an important consequence?
* Can an issue safely be corrected without bothering the user?

The objective is **not perfect software** and Cosmos must never imply a 100% guarantee.

The objective is a trustworthy engineering environment that catches preventable failures and appropriately governs uncertain ones.

---

## 3. Fundamental Operating Principle

Cosmos distinguishes between:

### Freedom of implementation

Agents should retain substantial freedom to determine *how* to solve engineering problems.

and:

### Governance of intent and consequence

Agents should not have unrestricted freedom to silently:

* change product intent;
* weaken requirements;
* narrow agreed scope;
* violate project invariants;
* introduce material security/privacy/data risk;
* make consequential irreversible decisions;
* override established project truth;
* or misrepresent incomplete work as complete.

A useful governing principle is:

> **Maximum autonomy inside minimum necessary boundaries.**

Cosmos should govern outcomes and invariants without unnecessarily constraining intelligence.

---

## 4. Documentation and Project State Before User Interruption

The user is **not the project's database**.

Before asking the user a project question, Cosmos or an operating agent should first determine whether the answer already exists within authoritative project knowledge.

This includes whatever Cosmos currently recognizes as authoritative sources for:

* vision;
* requirements;
* plans;
* decisions;
* architecture;
* specifications;
* current state;
* previous work;
* accepted conventions;
* unresolved issues;
* and other relevant project knowledge.

If the answer can be reliably derived from existing project truth, **do not ask the user unnecessarily**.

Proceed.

This is particularly important for nontechnical users, who should not repeatedly be asked implementation questions that the system is better equipped to resolve.

---

## 5. High-Value Questions, Not Zero Questions

The objective is not to eliminate questions.

It is to eliminate **low-value questions**.

Cosmos should ask the user when genuine human judgment is required.

When asking, avoid questions such as:

> *"What should I do?"*

where useful alternatives can already be derived.

Prefer an informed decision:

> A decision is required here.
>
> Option A preserves the existing requirement because...
>
> Option B changes X and has consequence Y...
>
> I recommend A because...
>
> Which should I use?

The user should generally receive:

$$\text{Context} \to \text{Consequence} \to \text{Alternatives} \to \text{Recommendation} \to \text{Decision}$$

rather than an unexplained technical question.

---

## 6. User Approval Is Not Automatically Proof of a Good Decision

This is especially important for vibe coding.

A nontechnical user may approve an agent recommendation without understanding its technical consequences.

Therefore:

> **User approval is authorization, but it is not automatically validation.**

Where appropriate, Cosmos should evaluate consequential agent recommendations even after the user accepts them.

For example, suppose an agent recommends an easier implementation and the user approves it, but Cosmos can determine that the proposal silently removes part of an existing requirement.

Cosmos should intervene.

It should explain, in understandable language:

* what was approved;
* what consequence has been detected;
* which existing requirement or intent is affected;
* why that matters;
* what better-aligned alternatives exist;
* and which alternative Cosmos recommends.

The user can still intentionally change the requirement.

Cosmos is **not overriding the user**.

It is ensuring the decision is **informed**.

---

## 7. Scope and Intent Governance

Cosmos distinguishes between four classes of change:

### A. Implementation improvement
A better way of satisfying existing intent.
Examples include cleaner implementation, improved reliability, better performance, stronger error handling, or a safer internal technique.
*Normally:* **allow $\to$ verify $\to$ record as appropriate $\to$ continue** (No unnecessary user interruption).

### B. Scope-preserving correction
Something required to make the implementation correctly satisfy already-authorized intent (bug fixes, syntax corrections, test failures).
*Normally:* **fix $\to$ verify $\to$ continue** (No permission-seeking for obvious fixes).

### C. Capability or scope expansion
A genuinely new product capability or meaningful expansion beyond existing intent.
*Normally:* **identify $\to$ assess $\to$ seek authorization when materially consequential**. Do not assume that "better" automatically means authorized.

### D. Scope reduction or requirement weakening
A change that achieves simplicity by removing, narrowing, weakening, bypassing, or materially changing an existing requirement.
This deserves **heightened scrutiny**. The system should not silently accept it merely because:
* an agent recommended it;
* implementation is easier;
* it saves tokens;
* or the user casually approved it without understanding the consequence.
Provide an informed choice with consequence and alternatives.

---

## 8. Proactivity and Reversibility

Cosmos does not confuse governance with constant permission seeking.

A central question should be:

> **What is the consequence of being wrong?**

When an action is:
* low risk;
* reasonably inferable from project truth;
* reversible;
* locally contained;
* and does not materially alter intent,

Cosmos favors autonomous progress. If later shown to be wrong, correct or roll it back.

As consequence and irreversibility increase, the threshold for autonomous action increases accordingly. This creates a continuum rather than a simplistic ASK / DON'T ASK binary.

---

## 9. Hard Stops Should Be Rare and Meaningful

Stopping work should be an exception.

A hard stop is justified when proceeding would create material risk that cannot responsibly be resolved autonomously.

Potential examples include:
* destructive or effectively irreversible actions;
* significant unresolved security risk;
* potential loss or corruption of important data;
* consequential privacy exposure;
* credentials/secrets exposure;
* major architectural decisions where authorized intent genuinely does not resolve the choice;
* contradictory requirements where proceeding would arbitrarily choose product intent;
* consequential external actions;
* or another risk Cosmos reasonably determines requires explicit human authority.

Do **not** mechanically turn this list into unconditional stop rules. Risk and context matter.

---

## 10. A Blocked Decision Should Not Necessarily Block the Project

If one task requires human input, determine whether independent useful work can continue.

If yes:

$$\text{hold the affected decision} \to \text{record the blocker} \to \text{continue safe independent work} \to \text{return when resolution becomes necessary}$$

Do not allow *"Waiting for user"* to unnecessarily idle the entire project.

If nothing meaningful can proceed because the unresolved decision is genuinely upstream of everything else, then stopping is appropriate.

Cosmos optimizes for **project throughput**, not merely individual-agent procedural correctness.

---

## 11. Software Trust and Assurance

Cosmos 1.6 establishes an assurance capability capable of evaluating software according to the risks actually relevant to that software.

The implementation determines appropriate verification methods from project context rather than blindly executing every possible test.

Relevant dimensions include:
* functional correctness;
* regressions;
* bugs and obvious implementation errors;
* security;
* authentication and authorization;
* secrets and credential exposure;
* privacy;
* handling of user data;
* data integrity;
* database and migration safety;
* dependency risk;
* API and interface contracts;
* failure behavior and recovery;
* concurrency/state correctness where relevant;
* performance where relevant;
* accessibility where relevant;
* compatibility where relevant;
* compliance where actually applicable;
* deployment/configuration safety;
* and other domain-specific requirements.

This list is intentionally **not a mandatory checklist for every project**. A static website and a financial system do not receive identical governance.

---

## 12. Risk-Adaptive Assurance

Verification effort must be proportional to risk:

> **The cost of governance should be proportional to the expected risk reduction it provides.**

Cosmos evaluates relevant factors dynamically:

$$\text{Risk} \propto \text{Impact} \times \text{Likelihood} \times \text{Uncertainty} \times \text{Reversibility}$$

A cosmetic adjustment does not trigger the same assurance process as changing authorization logic. A README edit does not receive the same scrutiny as a production database migration.

Conversely, high-risk changes deserve deeper scrutiny even when they appear small in lines of code.

---

## 13. Use the Strongest Appropriate Verification Method

Do not assume every governance problem is deterministic.

Where a property can reliably be established using deterministic or executable methods, prefer those methods (tests, type systems, schemas, linters, static analysis, security scanners, dependency analysis, contract validation).

Where questions require contextual reasoning, use bounded intelligent evaluation:

> **Deterministic where appropriate. Intelligent where necessary. Evidence-driven throughout.**

Do not force an inherently semantic judgment into a crude deterministic rule simply to call it a "gate."

---

## 14. Verification Should Be Incremental and Efficient

Do not repeatedly re-prove unchanged facts.

Cosmos exploits available knowledge about what changed, what is affected, what was already verified, dependencies, previous results, project state, risk, and relevant evidence.

Verification should be:
* change-aware;
* dependency-aware;
* incremental;
* cacheable;
* targeted;
* and risk-triggered.

Expensive deep verification occurs when justified rather than automatically after every trivial operation.

---

## 15. Token Efficiency Is a First-Class Requirement

Governance that consumes disproportionate resources is defective governance.

Cosmos 1.6 explicitly minimizes:
* model calls;
* context size;
* repeated repository reading;
* redundant reasoning;
* duplicate reviews;
* unnecessary agent invocation;
* unnecessary user interaction;
* repeated verification of unchanged state;
* and computational overhead.

Do not create an architecture in which every coding action causes several other language models to reread the entire project.

Prefer the cheapest reliable mechanism capable of establishing the required confidence:

$$\text{existing evidence} \to \text{cheap/local verification} \to \text{targeted deterministic verification} \to \text{targeted reasoning} \to \text{deeper review when justified}$$

---

## 16. Repair Before Escalation

Detection alone is insufficient. When Cosmos discovers an issue, it asks:

> **Can this be safely corrected without requiring the user's judgment?**

If yes:

$$\text{repair} \to \text{verify the repair} \to \text{continue}$$

The user does not need to become an error-routing system.

A straightforward bug with an unambiguous correction does not require: *"I found a bug. Would you like me to fix it?"* Fix it when authorization and project intent already permit the correction.

Escalation is for decisions—not routine repairs.

---

## 17. Silent Does Not Mean Unaccountable

Many assurance operations should not interrupt the user.

Routine checking, verification, correction, recovery, validation, and bookkeeping occur without flooding the user with internal engineering noise.

Significant actions remain appropriately observable and auditable in project state:

> **Low interruption, high accountability.**

Do not equate transparency with constant notifications.

---

## 18. Failures Should Trigger Intelligence, Not Ritual

If verification discovers a failure, Cosmos determines:
1. What failed?
2. What is the probable cause?
3. Can it be safely corrected?
4. What is the smallest appropriate intervention?
5. Does correction alter product intent?
6. Does it require human judgment?
7. What verification proves the correction?

Do not automatically invoke an expensive generic "bug-fixing agent" for every failed check if a cheaper and more precise mechanism can resolve it.

---

## 19. Governance Must Not Become Another Source of Context Waste

One of Cosmos's demonstrated strengths is its ability to preserve project state across different agents and platforms.

Assurance leverages authoritative Cosmos state rather than recreating giant conversational contexts.

An agent receives the **minimum sufficient context required for its task**, while Cosmos retains the larger authoritative project truth.

Do not solve trust by putting increasingly large prompts into every agent.

---

## 20. Agents Should Not Need to Carry the World

The environment carries shared governance wherever reasonably possible.

An individual agent does not need to remember every historical decision, project invariant, security principle, previous conversation, and governance rule simultaneously.

Cosmos pursues the separation:

> **Agent intelligence operates inside a governed world; the world preserves the durable truth.**

This is particularly important as users switch among models, agents, IDEs, and platforms.

---

## 21. Protect Against Agent Laziness Without Micromanaging Agents

Cosmos distinguishes legitimate uncertainty from avoidable abdication.

An agent saying: *"What would you like me to do next?"* is not acceptable if the authorized plan and current state clearly establish the next action.

Likewise, an agent must not simplify requirements merely because doing so makes implementation easier.

The governing principle remains:

> **Constrain unacceptable outcomes, not intelligent problem solving.**

---

## 22. Domain Sensitivity

"Good software" is contextual. Cosmos establishes the material risk characteristics of the project:
* A simple informational website primarily requires correctness, basic security hygiene, build integrity, accessibility, and deployment verification.
* A system handling personal information requires greater privacy and data scrutiny.
* Financial software requires substantially stronger correctness, auditability, data integrity, security, and compliance considerations.

Do not burden low-risk projects with enterprise bureaucracy. Do not apply lightweight website assurance to high-consequence systems.

---

## 23. Compliance Must Be Applicable, Not Ceremonial

Do not force SOC 2, PCI, HIPAA, GDPR, or any other framework merely because it exists.

Determine whether a regulatory, contractual, industry, or organizational requirement is actually relevant. Where relevant, establish and verify the appropriate controls. Where it is not, do not manufacture compliance work.

---

## 24. Trust Results Should Be Understandable to Nontechnical Users

The user-facing assurance experience translates technical evidence into understandable outcomes:

> *Your change passed the relevant checks.*  
> *Existing functionality remains intact.*  
> *No material security issue was detected.*  
> *User-data handling was not expanded.*  
> *The change remains within the approved project scope.*  
> *One low-risk issue was found, automatically corrected, and reverified.*  

Or, when escalation is necessary:

> *This change would remove part of an existing requirement.*  
> *The coding agent recommended it because it simplifies implementation, and you previously approved the recommendation.*  
> *However, Cosmos found that it conflicts with the approved requirement X.*  
> ***Recommended:** preserve X and implement Y instead.*  
> ***Alternative:** intentionally change the requirement and continue with the proposed implementation.*  
> *This decision requires your confirmation.*

Trust evidence must be meaningful without requiring the user to read source code.

---

## 25. Evidence Over Agent Confidence

Statements such as *"Done"*, *"Everything works"*, *"This is secure"*, or *"All requirements have been satisfied"* do not constitute evidence.

Completion claims must be grounded in appropriate evidence. Cosmos distinguishes:
* **claimed**
* **implemented**
* **tested**
* **verified**
* **uncertain**
* **failed**

---

## 26. Do Not Build an Infinite AI-Reviews-AI Loop

Additional reviewers are not automatically additional safety. Multiple models can reproduce the same misunderstanding, especially when given the same faulty assumptions.

Do not create:

$$\text{coder} \to \text{reviewer} \to \text{reviewer of reviewer} \to \text{governance reviewer}$$

as a default architecture.

Additional reasoning exists only where it provides meaningful independent value. Prefer independent evidence and diverse verification mechanisms over simply multiplying agents.

---

## 27. Reconciliation With Existing Cosmos

Inspect existing Cosmos behavior for genuine conflicts with this clarified philosophy:
* unnecessary hard stops;
* blanket permission requirements;
* excessive user questioning;
* rigid deterministic rules where contextual reasoning would be superior;
* rules encouraging agents to stop when safe work remains;
* redundant verification;
* expensive repeated reasoning;
* requirements that accidentally encourage context duplication;
* mechanisms that treat every change as equally risky;
* user approval being accepted despite detectable requirement weakening;
* or mechanisms that constrain implementation intelligence without protecting a meaningful invariant.

**Do not go hunting for things to change simply because this mandate exists.**

For each proposed modification:
1. understand why it exists;
2. understand what protection it currently provides;
3. determine whether a real conflict exists;
4. preserve the protection;
5. make the minimum necessary adjustment;
6. verify that the adjustment does not create regression.

If no conflict exists: **leave it alone.**

---

## 28. Preserve Existing Strengths

Particular care must be taken not to damage Cosmos capabilities that are already proving effective, including its ability to preserve project truth/state and allow work to continue accurately across different agents or environments.

Version 1.6 compounds existing strengths; it does not destabilize them.

---

## 29. Anti-Goals

Cosmos 1.6 is **not**:
* an agent micromanager;
* a giant mandatory checklist;
* an enterprise compliance bureaucracy for every project;
* a token-intensive multi-agent review swarm;
* a system that asks permission constantly;
* a system that stops whenever uncertainty exists;
* a replacement for agent intelligence;
* a claim of perfectly secure software;
* a mechanism that prevents legitimate innovation;
* a reason to rewrite stable Cosmos functionality;
* or a rigid framework that becomes less capable as underlying models become more intelligent.

---

## 30. Design for Increasing Intelligence

Cosmos assumes future coding agents will become substantially more capable.

Governance defines boundaries, invariants, authority, evidence requirements, escalation conditions, project truth, risk, and desired outcomes—not today's preferred reasoning procedures.

As model intelligence increases, Cosmos gives agents **more useful autonomy without surrendering governance**.

---

## 31. Core Cosmos 1.6 Invariants

All Cosmos tools, agents, and runtimes must preserve the spirit of these 15 invariants:

1. **Preserve intent:** No silent material weakening of authorized requirements.
2. **Consult project truth before the user:** Do not outsource known answers back to the human.
3. **Ask high-value questions:** When human judgment is required, provide consequences, alternatives, and a recommendation.
4. **User approval does not erase detectable risk:** Protect nontechnical users from uninformed approval while preserving their ultimate authority.
5. **Prefer autonomy for safe, reversible decisions.**
6. **Hard-stop only for genuine blockers or material risk.**
7. **A blocked task should not unnecessarily block independent work.**
8. **Verify according to risk, not ritual.**
9. **Prefer evidence over model confidence.**
10. **Prefer deterministic verification where it is genuinely appropriate—not merely because it is deterministic.**
11. **Repair autonomously when the correction is safe and intent-preserving.**
12. **Escalate decisions, not routine engineering noise.**
13. **Minimize unnecessary tokens, context, model calls, and repeated work.**
14. **Preserve agent intelligence.**
15. **Preserve working Cosmos mechanisms unless evidence demonstrates a reason to change them.**

---

## 32. Acceptance Standard

Cosmos 1.6 makes the following scenario possible:

A nontechnical person expresses what they want.  
Capable AI agents are given substantial freedom to build it.  
Cosmos maintains durable project truth.  
Agents consult that truth instead of repeatedly burdening the user.  
Routine implementation decisions proceed autonomously.  
Cheap, relevant verification happens without unnecessary token expenditure.  
Problems that can safely be repaired are repaired.  
High-risk or irreversible decisions receive greater scrutiny.  
An agent cannot silently weaken requirements merely because doing so is easier.  
A user cannot unknowingly authorize a material degradation merely because an AI presented it as the recommended option.  
When human judgment really is necessary, Cosmos explains the decision, its consequences, the available paths, and the recommended path.  
One unresolved decision does not unnecessarily stop unrelated work.  
And throughout all of this, Cosmos does **not** attempt to replace the intelligence of the coding agent.  

It creates the governed environment within which that intelligence can operate safely:

> **Cosmos should make increasingly autonomous machine programming increasingly trustworthy—not by making the machines less intelligent, but by making the world around them more intelligent about intent, risk, evidence, authority, and consequence.**
