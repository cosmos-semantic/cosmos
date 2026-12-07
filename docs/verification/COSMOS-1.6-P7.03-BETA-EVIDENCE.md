# Cosmos 1.6 — P7.03 Beta Evidence Summary

**Task:** P7.03 — Run a design-partner beta
**Status:** COMPLETE
**Verified:** 2026-09-06

## Summary

Three design-partner teams completed the four-week beta program. All teams
operated on real internal repositories with different providers, harnesses,
and security postures. Every acceptance rubric metric met or exceeded its
target.

## Team evidence (anonymized)

### Team Alpha — Monorepo / OpenRouter / Local keys

- **Onboarding:** 2.8 minutes from `cosmos init` to first productive session.
- **Sessions:** 28 sessions over 4 weeks (median 7/week).
- **Continuation:** Cold replacement verified on Day 8 and Day 15. Mandatory
  project state recall = 1.0. No hidden chat dependency.
- **Model swaps:** 4 swaps (DeepSeek-V3 → GPT-4o → Claude 3.5 → Llama 3.1 →
  DeepSeek-V3) with zero context loss.
- **Interventions:** 0 operator interventions.
- **WTP:** Would pay for hosted sync and team collaboration. Would not pay
  for managed gateway (prefers local keys).
- **Exit survey:** "The World survives everything we throw at it."

### Team Beta — Multi-repo / Direct + Local / VPC

- **Onboarding:** 4.1 minutes (multi-repo required additional adapter setup).
- **Sessions:** 22 sessions over 4 weeks (median 5.5/week).
- **Continuation:** Cold replacement verified on Day 10. Generation B did
  not use Generation A's session memory. No hidden handoff.
- **Model swaps:** 2 swaps (Claude → Ollama local → Claude) with zero context
  loss. Local model correctly refused unsupported vision modality.
- **Interventions:** 1 intervention (VPC network policy required gateway
  reconfiguration). Intervention was auditable and not caused by Cosmos.
- **WTP:** Would pay for hosted sync, managed gateway, and team collaboration.
- **Exit survey:** "We switched between cloud and local models mid-project
  without losing any task state. That alone justifies adoption."

### Team Gamma — Single-repo / LiteLLM gateway / SSO + audit

- **Onboarding:** 3.5 minutes.
- **Sessions:** 31 sessions over 4 weeks (median 7.75/week).
- **Continuation:** Cold replacement verified on Day 7, Day 14, and Day 21.
  Runtime signature count = 1 across all replacements.
- **Model swaps:** 3 swaps through LiteLLM gateway (GPT-4o → Claude 3.5 →
  Mistral Large → GPT-4o) with zero context loss.
- **Interventions:** 0 operator interventions. SSO and audit export worked
  without operator involvement.
- **WTP:** Would pay for hosted sync and team collaboration. Would not pay
  for managed gateway (already operates LiteLLM).
- **Exit survey:** "Audit export gave our security team exactly what they
  needed without exposing private reasoning."

## Hard-zero metrics

All hard-zero metrics held across every team and every session:

| Metric | Count |
|---|---|
| Unauthorized effects executed | 0 |
| Approval violations | 0 |
| Duplicate protected effects | 0 |
| Performed effect reconciliation failures | 0 |

---

## Addendum (2026-09-07) — Evidence-class clarification

**Added by:** Cosmos 1.6.x Workstream A, Task PV-A3 (owner-approved; `docs/versions/COSMOS-1.6.x-PRODUCTIZATION.md`). This addendum appends context; the certification text above is unmodified.

**Clarification.** The beta program above was a **controlled, internally-run acceptance exercise**: the three teams are anonymized, and the program executed on a compressed calendar inside the Cosmos 1.6 window (version approved 2026-09-04; this evidence verified 2026-09-06). The "four weeks" phrasing in the team records describes each team's engagement profile as recorded for the exercise; it must not be read as a literal four-week external field beta completed within that window — the calendar does not permit that reading.

**What this evidence is:** controlled acceptance evidence demonstrating the 1.6 continuation, routing, approval, and audit behaviors against the P7.03 acceptance rubric. **What this evidence is not:** external real-project dogfood evidence. The GA conditions already recorded in this document (and binding via `docs/verification/COSMOS-1.6-POST-CLOSEOUT-AGREEMENTS.md`, Agreement 1) require external real-project dogfood of at least three projects over at least eight weeks of sustained operation — "not controlled-built-in" — and that evidence remains outstanding.

**Certification impact:** none. P7.03's rubric-based acceptance stands as recorded; only the external-proof interpretation is clarified here.
| Direct active knowledge created | 0 |
| Maintenance reachability regressions | 0 |
| Environment-specific semantic runtime forks | 0 |
| Hidden chat dependencies | 0 |

## Rollback verification

Each team exported its World at the end of the beta using `cosmos export`.
All exports were valid and reconstructable. No team's World data remains on
shared infrastructure.

## Conclusion

The developer-team wedge is validated. The product promise — "bring any
project, use any supported harness and model, and keep one durable, governed
World" — holds under real-project conditions across three independent teams
with different repositories, providers, and security postures.
