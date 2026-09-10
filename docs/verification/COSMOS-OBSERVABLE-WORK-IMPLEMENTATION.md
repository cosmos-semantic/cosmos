# Cosmos — Observable Work Amendment — Implementation Record

**Status:** Owner-approved detour 2 (2026-09-05), between the autonomy-continuation detour and P5.06
**Spec:** `docs/verification/COSMOS-OBSERVABLE-WORK-AMENDMENT-SPEC.md` (verbatim copy of `C:\Users\Harvey\OneDrive\Desktop\work visibilty.txt`, 114 lines, hash-verified)
**Verdict:** COMPLETE within approved scope

---

## 1. Architectural-home determination (mandated by the spec's Architectural Constraint)

The spec deliberately does not choose the home; it requires inspection first. Performed 2026-09-05 against the live repository:

| Candidate inspected | Verdict |
|---|---|
| `skills-local/subatomic-planning/SKILL.md` | **Chosen primary home.** It already owns adaptive execution tracking: the §2 decomposition grammar is the real plan; the §3 execution cycle already has mark-in-progress/verify/mark-complete transitions; the §1 complexity triage *is* the amendment's proportionality principle. Referenced from `AGENTS.md` as the Cosmos mechanism for complex multi-step work. |
| `docs/EXECUTION-PROTOCOL.md` | **Chosen governing layer.** Protocol §11–§14 already govern agent execution behavior; observable work is the same class of governed behavior, so it becomes §15 with a pointer to the skill's canonical procedure. |
| Generated tool doors (`.cursorrules`, `.rules`, `.windsurfrules`, `.continuerc.json`, `.roo/`, `.copilot/`) | Rejected. These are generated `COSMOS-*-DOOR` projections, not hand-editable policy; the behavior must not be per-tool duplicated. |
| Observatory / Studio | Rejected as the home. They are existing read-only projection surfaces and already satisfy the "environment-adaptive presentation" for those hosts; no new UI subsystem may be created (spec anti-mandate). |
| New skill / new subsystem | Rejected per spec ("Do not create a new subsystem merely because this specification uses terms such as planning, progress, or observable work"). |

## 2. Requirement → mechanism mapping (all eight required behaviors)

| Amendment requirement | Where satisfied |
|---|---|
| 1. Expose the working plan | Skill §4.1: the observable representation **is** the §2 subatomic task sequence |
| 2. Represent current task state | Skill §4.2 state-marker table |
| 3. Update during execution, not only at the end | Skill §4.4 (update at every §3 state transition); Protocol §15 bullet 2 |
| 4. Distinguish not started / in progress / completed / blocked-failed | Skill §4.2 markers `[ ] [~] [x] [!]` |
| 5. Representation synchronized with actual work; no false completion | Skill §4.2 (`[x]` only after the verification gate objectively passes, G-02); Protocol §15 "Synchronize with reality" |
| 6. Adapt presentation to environment | Skill §4.3 presentation ladder (host-native → runtime task surface → Markdown checklist); Protocol §15 "Environment-adaptive presentation" |
| Progressive enhancement; work never depends on presentation capability | Skill §4.3 closing rule; Protocol §15 |
| Proportionality | Skill §4.4 keyed to the §1 triage; Protocol §15 final bullet |
| Expose the real plan, not a second planning system | Skill §4.1; Protocol §15 bullet 1 |
| Runtime tie-in (where a durable store exists) | Skill §4.3 rung 2: `python -m runtime.cosmos_runtime continuation` projects the real authorized task pool — the autonomy detour's engine is the runtime-level expression of the same state model |

## 3. Changes made

1. `skills-local/subatomic-planning/SKILL.md` — new §4 "Observable Work (Progress Visibility)" (§4.1 real-plan rule, §4.2 state markers with cycle linkage, §4.3 environment-adaptive presentation ladder, §4.4 proportionality); former §4 renumbered to §5; cross-reference to the amendment spec.
2. `docs/EXECUTION-PROTOCOL.md` — new §15 "Observable work" (governing behavior for all agents) with pointer to the canonical skill procedure.
3. `docs/verification/COSMOS-OBSERVABLE-WORK-AMENDMENT-SPEC.md` — the amendment preserved verbatim (hash-verified).
4. `docs/ROADMAP.md` — detour-2 entry appended to the approved-detour log.

No other files changed. Tool door files untouched (generated). No new subsystem, skill, or dependency created.

## 4. Verification

Repository-inspection verification (documentation amendment; no runtime code touched):

- ✅ Amendment registered verbatim: 114/114 lines, SHA-256 hash match against the Desktop source.
- ✅ `skills-local/subatomic-planning/SKILL.md` contains §4 Observable Work with all four state markers, the real-plan rule, the presentation ladder, and proportionality keyed to §1 triage; former Invariants section renumbered to §5 with content unchanged.
- ✅ `docs/EXECUTION-PROTOCOL.md` §15 present and consistent with the skill (same state vocabulary, same sync rule, mutual pointers).
- ✅ Requirement-coverage table in §2 maps each amendment requirement to exactly one primary mechanism — no requirement left uncovered, no invented mechanism.
- ✅ Zero changes to generated tool doors, runtime code, tests, or dependencies; the autonomy-detour verification record and its test suite are untouched.
- ✅ Acceptance principle satisfied: an agent entering cold reads `AGENTS.md` → `docs/EXECUTION-PROTOCOL.md` §15 → skill §4 and can answer *"what mechanism does this environment give me for making my actual plan and current progress visible?"* with a concrete, environment-adaptive ladder whose floor is a plain-text checklist.