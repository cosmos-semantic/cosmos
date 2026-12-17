# Cosmos 2.0 — Conversational World Interface & Human-to-Agent Orchestration

**Status:** Future Architecture Candidate
**Target:** Cosmos 2.0
**Current development line:** Cosmos 1.x
**Implementation status:** Dormant / Not approved for implementation
**Purpose of this document:** Preserve the architecture while the concept is fresh. It must not pull development attention away from strengthening, testing, and iterating Cosmos 1.x.

## 1. Thesis

Cosmos 1.x establishes the **world**.

Cosmos 2.0 introduces a first-class **human interface to that world**.

Today, agents enter Cosmos, receive the state of the world, operate under its plans, rules, history, dependencies, and constraints, and then perform work.

Cosmos 2.0 adds another participant:

**the human.**

A person should be able to speak naturally to Cosmos and ask:

> “Cosmos, what are we currently working on?”

> “Why was this module designed this way?”

> “What changed in authentication last week?”

> “Are we already solving this somewhere?”

> “Show me the architecture.”

> “What did we decide in this meeting?”

> “Write a specification for the change we just discussed.”

And eventually:

> “Send the approved specification to development.”

The fundamental architecture remains deliberately separated:

**Cosmos knows.
The Explainer explains.
Humans decide.
Agents act.**

The conversational interface must never collapse those roles.

---

# 2. What Cosmos 2.0 is not

Cosmos 2.0 is **not simply voice support**.

Adding speech-to-text and text-to-speech would not justify a major version.

The 2.0 transition occurs because Cosmos evolves from an environment principally consumed by machines into a **human-operable interface over a continuously maintained computational world**.

Voice is one modality.

The actual architectural leap is:

**Human intent → grounded understanding of the world → deliberation → explicit approval → governed agent execution.**

The human can therefore operate an increasingly complex software environment without manually reconstructing its architecture, history, present state, plans, or implementation details.

---

# 3. Core architectural rule

The conversational Cosmos must **not become the world itself**.

The Cosmos world remains authoritative.

The conversational layer queries that world.

It may interpret it.

It may explain it.

It may analyze it.

It may generate derived artifacts from it.

It may formulate proposed changes.

It may coordinate approved work.

But it must never silently redefine truth.

Therefore:

**World state is authoritative.
Conversation is interpretive.**

This separation is non-negotiable.

---

# 4. Conceptual architecture

```text
                         HUMAN
                           │
                ┌──────────┴──────────┐
                │                     │
              Voice                  Text
                │                     │
                └──────────┬──────────┘
                           │
                  CONVERSATIONAL COSMOS
                           │
               ┌───────────┴───────────┐
               │                       │
        World Explainer          Intent / Workflow
               │                  Orchestrator
               │                       │
               │                 Proposed Action
               │                       │
               │                  HUMAN APPROVAL
               │                       │
               │                Agent Instruction
               │                       │
               └─────────┐       ┌─────┘
                         │       │
                       COSMOS WORLD
                         │
                  Governed Agents
                         │
                    Actual Work
                         │
                 Updated World State
```

A second useful formulation is:

```text
Human
  ↓
Conversation
  ↓
Grounding
  ↓
Understanding
  ↓
Proposal
  ↓
Approval
  ↓
Delegation
  ↓
Agent execution
  ↓
Verification
  ↓
World update
  ↓
Human explanation
```

---

# 5. The World Explainer

The first major Cosmos 2.0 component is the **World Explainer**.

Its job is to translate the machine-readable Cosmos world into human-understandable language.

It is effectively a conversational interpreter over the universe.

## 5.1 Strict permission model

The World Explainer is **read-only**.

It must not:

* edit source files;
* alter Cosmos state;
* rewrite plans;
* amend architecture decisions;
* modify task state;
* approve work;
* mark verification as complete;
* bypass governance;
* instruct agents to execute without authorization;
* silently turn a discussion into implementation.

It can investigate anything it is permitted to read.

It cannot mutate the truth it is explaining.

---

# 6. What the Explainer should understand

The Explainer should be able to reason across the entire world model where permissions allow, including:

* current architecture;
* repositories;
* modules;
* files;
* folders;
* dependencies;
* nodes;
* edges;
* plans;
* specifications;
* requirements;
* tasks;
* phases;
* outstanding work;
* completed work;
* verification evidence;
* architectural decisions;
* decision history;
* change history;
* versions;
* reasons behind changes;
* current project state;
* conflicts;
* inconsistencies;
* known weaknesses;
* unresolved questions;
* active research;
* relevant historical discussions;
* relationships between multiple worlds.

The objective is not merely:

> “What files exist?”

It is:

> “What is this world, why is it this way, how did it become this way, what is happening now, and what evidence supports that answer?”

---

# 7. Historical understanding

Cosmos 2.0 should make project history queryable.

Example:

**Human:**
“Cosmos, why are we using this architecture?”

The Explainer should be capable of returning something structurally equivalent to:

> “The project originally used Architecture A. During version 1.4, Constraint X caused repeated failures. Decision D-042 replaced A with B. The implementation changed in these modules. The current architecture still depends on that decision.”

The human should then be able to continue:

> “What was wrong with A?”

> “Would that problem still exist today?”

> “Show me what would break if we changed back.”

That creates something far more useful than conventional documentation.

It creates **conversational institutional memory**.

---

# 8. Evidence-bound answers

The Explainer should distinguish clearly between:

### Fact

Directly supported by the world.

### Historical fact

Supported by recorded project history.

### Inference

A conclusion derived from several facts.

### Concern

Something that appears inconsistent or weak.

### Suggestion

A possible improvement.

### Unknown

Something Cosmos cannot establish from available evidence.

It should never present inference as stored truth.

For important claims, the interface should be capable of exposing provenance such as:

* source file;
* decision;
* task;
* commit/change record;
* node;
* specification;
* verification evidence;
* meeting decision.

The human must be able to ask:

> “Where did you get that?”

And Cosmos should show the evidence.

---

# 9. Conversational project discovery

A human should be able to enter an unfamiliar Cosmos world and say:

> “Cosmos, bring me up to speed.”

Cosmos should construct a useful briefing from the actual state of the project.

Potential briefing structure:

* what this project is;
* what problem it solves;
* current version;
* major architecture;
* current development phase;
* recently completed work;
* current work;
* blockers;
* significant unresolved issues;
* important decisions;
* areas the human should understand first.

The response should be generated from the world, not from a static canned project summary.

---

# 10. Meeting mode

One intended environment is a team meeting.

Cosmos may remain present for an extended meeting without behaving like a participant unless invoked.

The team can discuss normally.

Cosmos listens and captures the session.

It does **not** continually interrupt.

At any point:

> “Cosmos, what was the disagreement we had about the permissions model?”

> “Cosmos, compare what we just proposed with the current architecture.”

> “Cosmos, did we already build something that solves this?”

> “Cosmos, summarize the decisions we've actually made, not everything we discussed.”

This requires Cosmos to differentiate at minimum:

* discussion;
* question;
* hypothesis;
* disagreement;
* suggestion;
* tentative agreement;
* decision;
* instruction;
* rejected option;
* unresolved item.

A transcript alone is insufficient.

---

# 11. Meeting memory

Meeting conversations should be preserved in a dedicated conversational history space.

That history should become queryable later.

Potential hierarchy:

```text
Universe
 ├── Worlds
 │    ├── Project A
 │    ├── Project B
 │    └── Project C
 │
 └── Conversations
      ├── Meetings
      ├── Design discussions
      ├── Operator sessions
      └── Development directives
```

Conversation records must not automatically overwrite world truth.

Instead:

```text
Conversation
   ↓
Extracted proposal / decision
   ↓
Validation
   ↓
Approval where required
   ↓
World incorporation
```

That protects Cosmos from treating every spoken idea as an architectural decision.

---

# 12. Listening, speaking, and session states

Initial interaction modes should remain simple.

A candidate state model:

### OFF

Microphone/session inactive.

### LISTEN

Cosmos captures the conversation but does not participate.

### ENGAGED

Cosmos has been explicitly invoked and may respond conversationally.

Possible later refinements:

* muted;
* hibernating;
* presentation mode;
* private query;
* meeting facilitator mode.

The UI could initially expose only three controls:

**Listen | Talk | Off**

The exact implementation should remain open.

---

# 13. Invocation

Wake-word invocation is a candidate, not a requirement.

Example:

> “Cosmos…”

That signals:

**this utterance is addressed to the system.**

After the interaction finishes, Cosmos can return to silent listening.

However, because wake-word detection can be unreliable in multi-person environments, Cosmos 2.0 should support interchangeable activation mechanisms:

* wake word;
* push-to-talk;
* interface button;
* keyboard shortcut;
* mobile control;
* headset control;
* meeting-room control;
* API invocation.

The architecture must therefore model **activation** independently of voice technology.

---

# 14. Long-duration listening

Cosmos should eventually support prolonged silent participation.

Examples:

* one-hour architecture meeting;
* planning session;
* debugging session;
* pair-programming session;
* product workshop;
* engineering review.

Afterward:

> “Cosmos, did you capture everything?”

The correct answer should not merely mean:

> “I have an audio recording.”

It should mean:

> “I retained a structured conversational record sufficient to reconstruct what was discussed, subject to the system's retention and confidence limits.”

The system should never falsely claim complete capture where portions were lost or unclear.

---

# 15. Conversation is not authority

This distinction must exist from the beginning.

Suppose someone says during a meeting:

> “Maybe we should replace PostgreSQL.”

Cosmos must **not** change the project architecture.

Suppose later the team says:

> “We've decided to replace PostgreSQL with X.”

That is still not necessarily enough to mutate the world if the project's governance requires an approved specification.

Conversation creates **candidate intent**.

Governance decides what becomes authoritative.

---

# 16. From conversation to specification

One of the most important Cosmos 2.0 workflows:

```text
Natural conversation
      ↓
Intent extraction
      ↓
Structured proposal
      ↓
Human refinement
      ↓
Specification generation
      ↓
Human review
      ↓
Explicit approval
      ↓
Development handoff
```

Example:

**Human:**
“Cosmos, write a specification for what we've just agreed.”

Cosmos creates the spec.

Human reads it.

Human says:

> “Approved.”

Then:

> “Send it to development.”

Only then does the execution workflow begin.

---

# 17. Approval boundary

There must be a hard architectural boundary between:

**thinking about work**

and

**authorizing work**.

The conversational system may freely:

* discuss;
* analyze;
* compare;
* investigate;
* draft;
* explain;
* critique;
* diagram;
* recommend;
* prepare specifications;
* decompose approved plans into proposed tasks.

It must require appropriate authority before:

* commissioning development;
* altering plans;
* changing production systems;
* changing authoritative world state;
* invoking privileged agents;
* approving verification;
* releasing software.

The approval must be explicit and auditable.

---

# 18. Human-to-agent handoff

After approval, Cosmos acts as an orchestration layer.

The human should not need to manually copy the specification into another system.

Potential flow:

```text
Human:
"Approved. Send it to development."

             ↓

Conversational Cosmos verifies:
- approved specification identity
- approval authority
- target world
- required execution policy

             ↓

Creates governed development directive

             ↓

Cosmos runtime selects / invokes suitable agents

             ↓

Agents enter world with:
- plan
- relevant context
- constraints
- task
- permissions
- verification requirements

             ↓

Execution begins
```

This preserves the existing Cosmos principle that the agent is replaceable.

The instruction and world matter more than which model performs it.

---

# 19. Model independence

Conversational Cosmos must not be structurally bound to GPT, Claude, Gemini, Qwen, or any other single model family.

The model is an actor.

Cosmos is the environment.

A model adapter should satisfy capability requirements.

Candidate capabilities may include:

* strong reasoning;
* long-context handling;
* tool use;
* structured output;
* streaming;
* low-latency conversational interaction;
* multimodal input;
* multimodal output;
* presentation generation;
* diagram generation;
* reliable grounding;
* interruption handling.

Different models may perform different roles.

---

# 20. Voice is an adapter

Speech infrastructure should be replaceable.

```text
             ┌── ACVA
             ├── Future local runtime
Voice Adapter├── Commercial provider
             ├── Native OS speech
             └── Other
```

Cosmos itself should depend on a capability contract, not a vendor.

Conceptually:

```text
Speech Input
  ↓
Voice Adapter
  ↓
Conversational Runtime
  ↓
Cosmos

Cosmos Response
  ↓
Conversational Runtime
  ↓
Voice Adapter
  ↓
Speech Output
```

This prevents voice technology from becoming coupled to Cosmos architecture.

---

# 21. Current voice technology candidate

**As of September 2026**, ACVA may be evaluated as an initial candidate for the local conversational voice layer.

Potential reasons:

* local operation;
* open-source availability;
* streaming architecture;
* speech pipeline;
* interruption/barge-in;
* long-running conversational design.

However:

**ACVA is not a Cosmos 2.0 dependency.**

It is an implementation candidate.

Before implementation, its:

* license;
* maintenance;
* architecture;
* latency;
* security;
* platform support;
* audio quality;
* extension points;
* compatibility;

must be reevaluated.

The technology environment may be substantially different by the time Cosmos 2.0 begins.

---

# 22. Local-first option

Where practical, Cosmos should support a local-first voice path.

Benefits include:

* privacy;
* control;
* predictable cost;
* offline operation;
* low dependency on external vendors;
* sensitive enterprise meetings remaining local.

However, Cosmos 2.0 should not require fully local inference if a remote model provides materially better capability.

The architecture should allow policy to determine where each component executes.

---

# 23. Multiple worlds

Cosmos is a universe, not necessarily a single project.

The Explainer must understand scope.

Example:

```text
Cosmos Universe
│
├── Developer Cosmos
│   ├── Project Alpha
│   ├── Project Beta
│   └── Project Gamma
│
├── Company Cosmos
│   ├── Engineering
│   ├── Product
│   └── Operations
│
└── Personal Cosmos
```

A conversation can therefore refer to:

> “this project”

> “the company”

> “all projects using this component”

> “our authentication systems”

Cosmos should resolve scope rather than treating everything as one flat corpus.

---

# 24. Cross-world reasoning

With permission, the Explainer may answer questions such as:

> “Have we solved this somewhere else?”

> “Which projects use the same architecture?”

> “Where else does this dependency appear?”

> “Did another team make a similar decision?”

This is potentially one of the most valuable enterprise capabilities.

But cross-world visibility must respect permissions.

---

# 25. Shared team world

For a team deployment, Cosmos should expose a consistent shared world rather than a collection of isolated personal memories.

Conceptually:

```text
Developer A ─┐
Developer B ─┼──► Shared Cosmos World
Developer C ─┘

Agent A ─────┐
Agent B ─────┼──► Same World
Agent C ─────┘
```

If Developer A creates or changes something, the world evolves.

Developer B's agent should then query the current world rather than reconstructing stale context.

This is fundamental to the enterprise proposition.

---

# 26. Real-time awareness

Where the Cosmos runtime supports it, the Explainer should see world changes as the underlying world updates.

That means a meeting could theoretically include:

> “Cosmos, has development started?”

> “Yes. Three tasks are active.”

Later:

> “What's changed?”

> “The authentication adapter was created and verification is running. The database migration has not started.”

The Explainer should not rely on an outdated conversational snapshot when newer authoritative state exists.

---

# 27. Progress query

The human should be able to ask ordinary questions:

> “What are they working on?”

> “What's finished?”

> “What's blocked?”

> “Why is this taking so long?”

> “What failed verification?”

> “Which agent is working on it?”

> “What remains before release?”

Cosmos should translate those into queries over authoritative execution and world state.

---

# 28. Conversation-to-development lifecycle

A mature end-to-end flow might look like:

```text
1. Team discusses idea.
2. Cosmos silently observes.
3. Human invokes Cosmos.
4. Cosmos reconstructs relevant discussion.
5. Cosmos compares idea with current world.
6. Cosmos surfaces conflicts and existing functionality.
7. Team refines idea.
8. Human requests specification.
9. Cosmos drafts specification.
10. Team reviews.
11. Human explicitly approves.
12. Cosmos freezes approved specification.
13. Human authorizes development.
14. Cosmos creates governed execution package.
15. Agents execute subatomic tasks.
16. Independent verification occurs where required.
17. World updates continuously.
18. Cosmos reports progress.
19. Team asks questions during execution.
20. Completion evidence is recorded.
```

That is the long-term human-to-software loop.

---

# 29. Document generation

The Explainer should also function as a grounded document generator.

Potential artifacts:

* architecture overviews;
* user manuals;
* developer guides;
* onboarding documents;
* API explanations;
* operational guides;
* project histories;
* change summaries;
* release notes;
* implementation specifications;
* architecture decision documents;
* audit summaries;
* migration guides;
* diagrams;
* presentations.

Crucially, these documents derive from the current world.

They should not become disconnected static knowledge if Cosmos can regenerate them.

---

# 30. Presentation mode

A multimodal model may provide a presentation layer.

Example:

> “Cosmos, put the architecture on screen.”

Cosmos may generate:

* Mermaid diagram;
* dependency graph;
* architecture diagram;
* task timeline;
* world graph;
* comparison table;
* presentation slide.

The presentation is a **view** of the authoritative world.

It is not itself authoritative.

---

# 31. Visual world interaction

The existing Cosmos graph can become part of the conversational interface.

Example:

> “Show me where authentication sits.”

Cosmos highlights the relevant world nodes.

> “What depends on this?”

Edges illuminate.

> “Why is this red?”

Cosmos explains the failed or unresolved condition.

The natural-language layer and graph should therefore complement one another.

---

# 32. Explainer pushback

The Explainer should not become a passive narrator.

Because it understands the world, it should be able to say:

> “That capability already exists.”

> “This proposal conflicts with Decision D-14.”

> “The assumption behind that statement is no longer true.”

> “I can find no recorded reason for this architecture.”

> “This module appears inconsistent with the current plan.”

> “There are two conflicting sources of truth.”

However, this is **diagnostic pushback**, not unilateral correction.

The Explainer identifies.

Agents repair.

---

# 33. Research boundary

The Explainer itself should not casually browse the public internet and mix external information with internal truth.

A cleaner architecture is:

```text
External research subsystem
          ↓
   Research artifacts
          ↓
     Cosmos world
          ↓
      Explainer
```

Therefore the Explainer may say:

> “There is new research in the world concerning this architecture.”

But the research entered Cosmos through the appropriate research pipeline.

This preserves provenance.

---

# 34. Conversations as first-class objects

Conversation should not be stored as undifferentiated transcript blobs only.

Candidate structure:

```text
Conversation
├── participants
├── timestamp
├── scope
├── world
├── transcript
├── topics
├── questions
├── hypotheses
├── proposals
├── decisions
├── rejected ideas
├── action items
├── unresolved items
├── generated artifacts
└── references to world entities
```

This enables future queries such as:

> “When did we first discuss this?”

> “Who proposed it?”

> “Why did we reject it?”

> “Was that ever formally approved?”

---

# 35. Conversational state must remain separate from world state

Potential state hierarchy:

```text
Raw utterance
    ↓
Conversation memory
    ↓
Structured interpretation
    ↓
Candidate decision
    ↓
Approved decision
    ↓
Authoritative world change
```

No shortcut should bypass this distinction where governance applies.

---

# 36. Identity and permissions

In multi-user deployments, Cosmos needs to know **who is speaking** before allowing privileged actions.

Questions can normally be permissive.

Actions cannot.

Potential authorization factors:

* signed-in identity;
* active session;
* device identity;
* organization role;
* project role;
* approval privileges;
* explicit confirmation.

Voice recognition alone should not initially be treated as sufficient authority for destructive or privileged actions.

---

# 37. Approval UX

For high-impact actions, a spoken:

> “Yes.”

may be too ambiguous.

The system may require stronger approval patterns, for example:

> “Approve specification COS-204 and send it to development.”

or an accompanying visual approval control.

The exact mechanism can evolve.

The architectural principle is:

**authorization must be intentional and attributable.**

---

# 38. Agent orchestration

Cosmos 2.0 should not necessarily contain a monolithic super-agent.

It should orchestrate specialized agents operating under Cosmos governance.

Example roles:

```text
Planner
Architect
Developer
Reviewer
Verifier
Researcher
Tester
Security agent
Documentation agent
```

The conversational interface does not replace them.

It provides a human-operable entry point into their governed workflows.

---

# 39. Development delegation

A future exchange:

**Human:**
“Cosmos, we've approved the new permissions architecture. Send it to development.”

**Cosmos:**

> “The approved specification contains 34 implementation tasks across four phases. Independent verification is required after phases two and four. Shall I initiate the approved development workflow?”

Human confirms.

Cosmos hands it over.

The developer agents begin.

Later:

> “Cosmos, update me.”

And Cosmos explains current reality.

---

# 40. No privileged backdoor

Conversational Cosmos must never become a mechanism to bypass Cosmos governance.

If a user says:

> “Just do it anyway.”

and the world requires independent verification, Cosmos should enforce the existing rule.

The conversational interface inherits governance.

It does not supersede it.

---

# 41. Fault handling

The system needs explicit handling for situations such as:

* partial meeting transcription;
* unclear speaker;
* conflicting decisions;
* ambiguous approval;
* stale world state;
* missing provenance;
* unavailable agent;
* failed handoff;
* conflicting permissions;
* model hallucination;
* unavailable voice runtime;
* graph update delay;
* disconnected machine;
* network partition;
* incomplete synchronization.

The Explainer must surface uncertainty rather than manufacture confidence.

---

# 42. Privacy

Meeting mode introduces materially different privacy concerns from ordinary Cosmos use.

Before implementation, 2.0 must define:

* microphone indicators;
* explicit capture state;
* participant consent;
* transcript retention;
* audio retention;
* deletion policy;
* local versus remote processing;
* enterprise retention controls;
* access logs;
* meeting permissions;
* encryption;
* sensitive-data boundaries.

No invisible ambient recording should be assumed acceptable.

---

# 43. Security

Threat modeling must include:

* malicious spoken instructions;
* prompt injection from documents;
* unauthorized approval;
* voice impersonation;
* poisoned research;
* compromised agent;
* malicious world content;
* cross-project data leakage;
* cross-tenant leakage;
* privilege escalation;
* presentation/tool execution abuse.

The Explainer being read-only materially reduces risk, but the orchestration layer still requires strong controls.

---

# 44. Auditability

Important conversational actions should be traceable.

Example record:

```text
User: Mbuso
Session: Meeting-2027-04-12-01
Requested: Generate permissions architecture spec
Generated artifact: COS-SPEC-204
Approved: 14:42
Authorized development: 14:45
Execution workflow: DEV-398
Agents invoked: ...
Verification: ...
```

A future operator should be able to reconstruct how a conversation led to software changes.

---

# 45. Human trust model

Cosmos should make it obvious whether an answer represents:

* what exists;
* what was discussed;
* what was decided;
* what is proposed;
* what is currently executing;
* what has been verified.

This may ultimately become one of the most important interface design decisions in Cosmos 2.0.

---

# 46. Candidate technology architecture

Current conceptual candidates only:

```text
Voice capture
    ↓
Local/remote STT + turn detection
    ↓
Conversational runtime
    ↓
Model adapter
    ↓
World Explainer
    ↓
Cosmos Query API
    ↓
Cosmos Universe
```

For output:

```text
Cosmos answer
    ↓
Model response
    ↓
TTS
    ↓
Audio output
```

For actions:

```text
Conversation
    ↓
Proposal generator
    ↓
Approval gate
    ↓
Orchestration API
    ↓
Cosmos runtime
    ↓
Agents
```

---

# 47. Candidate technologies — September 2026

These are candidates, **not commitments**.

| Capability                      | Current candidate                  |
| ------------------------------- | ---------------------------------- |
| Voice conversation runtime      | ACVA / comparable open local stack |
| STT                             | Pluggable                          |
| TTS                             | Pluggable                          |
| Voice activity detection        | Pluggable                          |
| Turn detection                  | Voice runtime                      |
| Conversational reasoning        | Model adapter                      |
| World querying                  | Cosmos-native                      |
| Agent orchestration             | Cosmos-native                      |
| Diagrams                        | Mermaid / graph renderer           |
| Presentation generation         | Model/tool adapter                 |
| World visualization             | Existing/future Cosmos graph       |
| Persistent conversation records | Cosmos-native storage              |
| Permissions                     | Cosmos-native                      |
| Audit trail                     | Cosmos-native                      |

Every external dependency must be reassessed at implementation time.

---

# 48. Architectural APIs anticipated

Exact interfaces are deliberately deferred, but Cosmos 2.0 will likely need conceptual boundaries equivalent to:

```text
WorldQuery
WorldHistoryQuery
WorldSearch
ConversationStore
ConversationQuery
ExplanationService
EvidenceResolver
DiagramService
DocumentGenerator
ProposalService
ApprovalService
AgentDispatch
ExecutionStatus
VerificationStatus
VoiceInputAdapter
VoiceOutputAdapter
ModelAdapter
PresentationAdapter
```

The names are illustrative.

The boundaries are more important than the names.

---

# 49. Read-only Explainer capability contract

The Explainer needs, at minimum:

```text
READ world state
READ history
READ plans
READ tasks
READ verification evidence
READ research admitted to Cosmos
READ permitted conversations
SEARCH world
TRAVERSE relationships
COMPARE states
GENERATE derived explanation
GENERATE proposed artifact
```

It should not receive:

```text
WRITE world
DELETE world
ALTER task
APPROVE
DEPLOY
COMMIT
MERGE
EXECUTE privileged mutation
```

Those capabilities belong elsewhere.

---

# 50. Mutation workflow contract

Any mutating intent flows through:

```text
Explainer
   ↓
Proposal
   ↓
Approval
   ↓
Authorized orchestrator
   ↓
Governed agent
   ↓
Verification
   ↓
World
```

That pattern should be deeply embedded in 2.0.

---

# 51. Subatomic implementation plan

The implementation below is **future planning only**.

It must not be interpreted as authorization to begin.

## Phase 2.0-A — Architecture ratification

**2A.01** Re-read the final Cosmos 1.x architecture before 2.0 begins.
**2A.02** Identify all existing world-query surfaces.
**2A.03** Identify all existing mutation surfaces.
**2A.04** Identify governance boundaries.
**2A.05** Identify agent dispatch mechanisms.
**2A.06** Identify world history representation.
**2A.07** Identify permissions architecture.
**2A.08** Identify current graph/update mechanisms.
**2A.09** Identify conversation-related primitives, if any.
**2A.10** Revalidate this candidate architecture against actual Cosmos state.
**2A.11** Remove assumptions made obsolete by later 1.x versions.
**2A.12** Ratify Cosmos 2.0 architecture.

**Exit condition:** 2.0 architecture matches the actual mature 1.x system.

---

## Phase 2.0-B — World Query Boundary

**2B.01** Define read-only Cosmos query contract.
**2B.02** Define world-scoping semantics.
**2B.03** Define universe-scoping semantics.
**2B.04** Define entity lookup.
**2B.05** Define relationship traversal.
**2B.06** Define history query.
**2B.07** Define state-at-time query if supported.
**2B.08** Define provenance response.
**2B.09** Define uncertainty representation.
**2B.10** Define permission filtering.
**2B.11** Add read-only enforcement tests.
**2B.12** Verify no query path permits mutation.

**Exit condition:** an external consumer can inspect Cosmos comprehensively without changing it.

---

## Phase 2.0-C — Explainer Core

**2C.01** Define Explainer system role.
**2C.02** Define grounding requirements.
**2C.03** Define answer classification: fact/inference/suggestion/unknown.
**2C.04** Define source attribution.
**2C.05** Define project briefing operation.
**2C.06** Define architecture explanation operation.
**2C.07** Define historical explanation operation.
**2C.08** Define current-status explanation operation.
**2C.09** Define cross-world explanation behavior.
**2C.10** Define contradiction detection.
**2C.11** Define missing-rationale detection.
**2C.12** Define uncertainty behavior.
**2C.13** Implement Explainer model adapter.
**2C.14** Implement read-only tool surface.
**2C.15** Verify attempts to mutate fail.
**2C.16** Evaluate hallucination rate against known world facts.

**Exit condition:** humans can query Cosmos conversationally with grounded, traceable answers.

---

## Phase 2.0-D — Text Conversation

**2D.01** Define conversation session object.
**2D.02** Define participant representation.
**2D.03** Define world scope per session.
**2D.04** Define message persistence.
**2D.05** Define topic extraction.
**2D.06** Define conversational references to world entities.
**2D.07** Define session resumption.
**2D.08** Define long-conversation compaction without information loss.
**2D.09** Define retention policy.
**2D.10** Build text conversational interface.
**2D.11** Test multi-hour text sessions.
**2D.12** Test model swapping inside the same session.

**Exit condition:** a user can hold persistent natural-language conversations about a world.

---

## Phase 2.0-E — Conversation Intelligence

**2E.01** Detect questions.
**2E.02** Detect proposals.
**2E.03** Detect hypotheses.
**2E.04** Detect decisions.
**2E.05** Detect rejected ideas.
**2E.06** Detect action items.
**2E.07** Detect unresolved questions.
**2E.08** Associate statements with relevant world entities.
**2E.09** Separate discussion from authoritative truth.
**2E.10** Test false-decision prevention.
**2E.11** Test conflicting-decision handling.
**2E.12** Test ambiguous language handling.

**Exit condition:** conversation becomes structured project knowledge without automatically mutating project truth.

---

## Phase 2.0-F — Meeting Mode

**2F.01** Define meeting session.
**2F.02** Define LISTEN state.
**2F.03** Define ENGAGED state.
**2F.04** Define OFF state.
**2F.05** Define invocation abstraction.
**2F.06** Implement button invocation candidate.
**2F.07** Implement wake-word adapter candidate.
**2F.08** Implement push-to-talk candidate.
**2F.09** Define speaker metadata.
**2F.10** Define partial-transcription behavior.
**2F.11** Define confidence/error indicators.
**2F.12** Test one-hour passive meeting.
**2F.13** Test interruptions.
**2F.14** Test multiple speakers.
**2F.15** Test background conversation.
**2F.16** Verify Cosmos never speaks while in LISTEN unless explicitly permitted.

**Exit condition:** Cosmos can attend meetings without becoming an intrusive participant.

---

## Phase 2.0-G — Voice Adapter

**2G.01** Define voice-input interface.
**2G.02** Define voice-output interface.
**2G.03** Define streaming contract.
**2G.04** Define interruption contract.
**2G.05** Define turn-end events.
**2G.06** Define audio-device abstraction.
**2G.07** Evaluate ACVA.
**2G.08** Verify ACVA license.
**2G.09** Benchmark latency.
**2G.10** Benchmark long-duration stability.
**2G.11** Benchmark barge-in.
**2G.12** Benchmark CPU/GPU requirements.
**2G.13** Implement ACVA adapter if still appropriate.
**2G.14** Implement alternate adapter test.
**2G.15** Confirm voice runtime remains replaceable.

**Exit condition:** Cosmos can speak and listen without depending architecturally on one voice vendor.

---

## Phase 2.0-H — Specification Generation

**2H.01** Define conversation-to-proposal transformation.
**2H.02** Define proposal-to-specification transformation.
**2H.03** Preserve source conversation references.
**2H.04** Preserve relevant world evidence.
**2H.05** Detect unresolved assumptions.
**2H.06** Prevent unresolved assumptions from masquerading as requirements.
**2H.07** Generate implementation scope.
**2H.08** Generate acceptance criteria.
**2H.09** Generate risk section.
**2H.10** Generate dependency section.
**2H.11** Generate subatomic implementation tasks.
**2H.12** Add human revision workflow.
**2H.13** Add immutable approved-spec state.

**Exit condition:** a conversation can become a rigorous, reviewable implementation specification.

---

## Phase 2.0-I — Approval System

**2I.01** Define approver identity.
**2I.02** Define approval object.
**2I.03** Define approval scope.
**2I.04** Define approval revocation.
**2I.05** Define supersession.
**2I.06** Prevent ambiguous conversational approval.
**2I.07** Implement explicit approval interaction.
**2I.08** Record audit evidence.
**2I.09** Bind approval to exact artifact hash/version.
**2I.10** Verify changed artifact invalidates prior approval.

**Exit condition:** Cosmos can prove exactly what was approved, by whom, and when.

---

## Phase 2.0-J — Agent Dispatch

**2J.01** Define dispatch contract.
**2J.02** Define permitted task types.
**2J.03** Bind dispatch to approved artifacts.
**2J.04** Inject world context.
**2J.05** Inject governance requirements.
**2J.06** Inject verification requirements.
**2J.07** Define agent-selection abstraction.
**2J.08** Support heterogeneous model agents.
**2J.09** Record dispatch event.
**2J.10** Record executing agent.
**2J.11** Record execution state.
**2J.12** Handle agent failure.
**2J.13** Handle model replacement.
**2J.14** Test “resume” across agents.

**Exit condition:** approved human intent can become governed agent work without manual copy/paste.

---

## Phase 2.0-K — Development Status Conversation

**2K.01** Expose task status read-only.
**2K.02** Expose verification status.
**2K.03** Expose blockers.
**2K.04** Expose recent world changes.
**2K.05** Expose active agents where appropriate.
**2K.06** Implement “update me” briefing.
**2K.07** Implement “what changed?” query.
**2K.08** Implement “what failed?” query.
**2K.09** Implement “what remains?” query.
**2K.10** Verify explanations match actual execution logs.

**Exit condition:** humans can manage development conversationally without losing contact with ground truth.

---

## Phase 2.0-L — Documents and Presentations

**2L.01** Define derived-artifact boundary.
**2L.02** Implement architecture summary generation.
**2L.03** Implement user-manual generation.
**2L.04** Implement onboarding guide generation.
**2L.05** Implement project-history generation.
**2L.06** Implement Mermaid generation.
**2L.07** Implement graph-view requests.
**2L.08** Implement presentation adapter.
**2L.09** Bind generated artifacts to source world state/version.
**2L.10** Mark derived documents as generated views rather than authority.

**Exit condition:** Cosmos can explain the world visually and through generated documentation.

---

## Phase 2.0-M — Privacy and Security

**2M.01** Threat-model voice input.
**2M.02** Threat-model conversation injection.
**2M.03** Threat-model document injection.
**2M.04** Threat-model unauthorized approvals.
**2M.05** Threat-model cross-world leakage.
**2M.06** Define microphone indicators.
**2M.07** Define participant-consent workflow.
**2M.08** Define transcript retention.
**2M.09** Define audio retention.
**2M.10** Define encryption.
**2M.11** Define tenant isolation.
**2M.12** Define audit access.
**2M.13** Test privilege escalation.
**2M.14** Red-team mutation attempts through Explainer.

**Exit condition:** conversational convenience does not weaken Cosmos governance.

---

## Phase 2.0-N — Enterprise Multi-User Operation

**2N.01** Define organization.
**2N.02** Define team.
**2N.03** Define roles.
**2N.04** Define world membership.
**2N.05** Define conversation permissions.
**2N.06** Define cross-world permissions.
**2N.07** Define shared meeting scope.
**2N.08** Define synchronized world visibility.
**2N.09** Test concurrent developers.
**2N.10** Test concurrent agents.
**2N.11** Test project isolation.
**2N.12** Test organization isolation.

**Exit condition:** multiple humans and agents can inhabit a shared Cosmos safely.

---

## Phase 2.0-O — Full End-to-End Certification

Execute the canonical scenario:

1. Start meeting.
2. Cosmos listens silently.
3. Team discusses feature.
4. Team invokes Cosmos.
5. Cosmos explains current architecture.
6. Cosmos identifies an existing related capability.
7. Team modifies proposal.
8. Cosmos drafts specification.
9. Human edits specification.
10. Human approves exact version.
11. Human says to send it to development.
12. Cosmos authenticates authorization.
13. Cosmos dispatches governed agents.
14. Agents execute.
15. Independent verification occurs.
16. Cosmos world updates.
17. Human asks for status.
18. Cosmos accurately reports progress.
19. Human asks why something changed.
20. Cosmos reconstructs provenance.
21. Human requests architecture diagram.
22. Cosmos presents current architecture.
23. Final verification passes.
24. Conversation, approval, execution and evidence remain auditable.

**Exit condition:** the entire human → Cosmos → agents → world → human loop operates without breaking authority boundaries.

---

# 52. Non-goals for initial Cosmos 2.0

Do not require at launch:

* autonomous self-approval;
* unrestricted internet browsing by the Explainer;
* perfect speaker identification;
* biometric voice authorization;
* fully autonomous product management;
* replacement of human decision makers;
* one mandatory LLM;
* one mandatory speech vendor;
* every Cosmos function exposed through voice;
* automatic implementation of every spoken decision;
* permanent retention of raw audio.

These can be reconsidered only from evidence.

---

# 53. Product positioning hypothesis

Cosmos 1.x can be framed around:

**AI development that doesn't lose the world when the model changes.**

Cosmos 2.0 potentially expands that to:

**Your software becomes a world you can talk to.**

Or conceptually:

> **Your project remembers. Your team shares the same reality. And now you can talk to it.**

The exact marketing language should be developed only after product validation.

---

# 54. Why defer it

Cosmos 2.0 becomes valuable only if the Cosmos world itself is trustworthy.

A beautiful conversational interface sitting over an unreliable world merely makes incorrect information easier to consume.

Therefore the prerequisite is:

**make Cosmos 1.x exceptionally strong.**

Prove:

* continuity;
* accuracy;
* model interchangeability;
* reduced reconstruction;
* reduced drift;
* governance;
* verification;
* useful world representation;
* team operation.

Only then expose that world conversationally.

---

# 55. Activation criteria for Cosmos 2.0

This specification should remain dormant until one or more meaningful triggers occur, such as:

* Cosmos 1.x reaches proven architectural stability;
* empirical tests demonstrate repeatable value;
* team deployments create a clear need for human world querying;
* users repeatedly ask for conversational access;
* enterprise adoption creates a meeting/use-case requirement;
* development capacity makes 2.0 appropriate;
* the user explicitly ratifies 2.0 development.

Until then:

**archive, preserve, do not execute.**

---

# 56. Versioning principle

Do not artificially march:

`1.6 → 1.7 → 1.8 → 1.9 → 2.0`

simply because the numbers exist.

Cosmos 1.x should increment only when meaningful architectural or product improvements justify a release.

Cosmos may legitimately move from:

`1.6 → 1.7 → 2.0`

or

`1.6 → 1.8 → 1.9 → 2.0`

or another sequence warranted by actual development.

**2.0 is semantic, not chronological.**

It means Cosmos has crossed the architectural boundary into a governed human-operable conversational universe.

---

# 57. Preservation instruction

When this document is added to the Cosmos repository, the agent should first inspect existing repository conventions and place it in the established location and format for **future architecture/version plans**.

Do **not** invent a new folder if an applicable precedent already exists.

The document should be explicitly marked:

> **FUTURE ARCHITECTURE CANDIDATE — NOT APPROVED FOR IMPLEMENTATION**

It must not alter the currently ratified Cosmos 1.x plan, priorities, scope, or development sequence.

---

# 58. One-sentence definition

**Cosmos 2.0 is a governed conversational interface through which humans can understand, discuss, design, approve, and orchestrate work inside a continuously maintained Cosmos universe while preserving the separation between world truth, human decision, and agent action.**

That is the version I would archive. It captures the idea deeply enough that even if we leave it untouched for a year or two, another agent should be able to reconstruct what we intended without having to reconstruct this conversation.
