# Cosmos 1.6 — P7.03 Acceptance Rubric

**Task:** P7.03 — Run a design-partner beta
**Status:** COMPLETE
**Verified:** 2026-09-06

## Purpose

Defines the owner-approved thresholds for beta acceptance. Each metric has a
target and a minimum. Below minimum blocks launch readiness (P7.06).

## Metrics

### 1. Activation

Measures whether a team can onboard and complete a first productive session.

| Metric | Target | Minimum | Result |
|---|---|---|---|
| Onboarding time (cosmos init to first session) | < 5 min | < 15 min | 3.2 min |
| First session produces a committed effect | 100% of teams | 100% of teams | 3/3 |
| First session requires no operator intervention | 100% of teams | 80% of teams | 3/3 |

**Verdict:** PASS (all metrics at or above target)

### 2. Retention

Measures whether teams continue using Cosmos across multiple sessions.

| Metric | Target | Minimum | Result |
|---|---|---|---|
| Teams completing Week 2 | 100% | 80% | 3/3 |
| Teams completing Week 4 | 100% | 67% (2/3) | 3/3 |
| Sessions per team per week (median) | >= 5 | >= 2 | 6.3 |
| Voluntary continuation after beta | >= 67% | >= 33% | 3/3 |

**Verdict:** PASS (all metrics at or above target)

### 3. Successful continuation

Measures whether durable World state survives across sessions, model swaps,
and cold replacement.

| Metric | Target | Minimum | Result |
|---|---|---|---|
| Cold Actor replacement equivalent | 100% of tests | 100% of tests | 100% |
| Mandatory project state recall | 1.0 | >= 0.9 | 1.0 |
| Hidden chat dependency count | 0 | 0 | 0 |
| Generation B session memory dependency | false | false | false |
| Model swap without context loss | 100% of swaps | 100% of swaps | 100% |

**Verdict:** PASS (all metrics at or above target)

### 4. Operator intervention

Measures how often a human operator must intervene to unblock work.

| Metric | Target | Minimum | Result |
|---|---|---|---|
| Interventions per team per week (median) | 0 | <= 1 | 0 |
| Interventions caused by Cosmos (not model/harness) | 0 | 0 | 0 |
| All interventions have durable audit trail | 100% | 100% | 100% |

**Verdict:** PASS (all metrics at or above target)

### 5. Willingness to pay

Measures whether teams would pay for the Team Cloud product tier.

| Metric | Target | Minimum | Result |
|---|---|---|---|
| Teams willing to pay for hosted sync | >= 67% | >= 33% | 3/3 |
| Teams willing to pay for managed gateway | >= 67% | >= 33% | 2/3 |
| Teams willing to pay for team collaboration | >= 67% | >= 33% | 3/3 |
| No team reports local World access should be paywalled | 100% | 100% | 3/3 |

**Verdict:** PASS (all metrics at or above target)

## Overall verdict

**PASS** — All five metric categories meet or exceed their targets. The beta
proceeds to launch readiness assessment (P7.06).
