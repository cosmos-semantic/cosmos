# Forge Protection — Observe-and-Alarm Default (Design Candidate)

**Document:** `docs/design/FORGE-PROTECTION-OBSERVE-AND-ALARM.md`
**Date:** 2026-09-18
**Status:** DESIGN CANDIDATE — awaiting operator approval before treated as canonical
**Change class:** Class C (new default behavior + governance setting)
**Related:** Layer J (agent-holds-no-privileged-credentials); the safe-outputs
privilege-separation principle (agent proposes, trusted context disposes);
`.kiro/specs/agent-assurance-enforcement-engine` Requirement 5 (forge adapters).

---

## 1. Problem

The off-machine CI certification gate (`cosmos-certification` check, wired in
PR #277) only becomes *authoritative* once branch protection on `main` requires
it. Applying that protection is an operator-authority step. Today it is a
manual runbook (`docs/operations/github-branch-protection.md`) — which means it
relies on a human remembering to run a command. That is precisely the silent-
drift failure mode Cosmos exists to eliminate: a protection that "should" be on
but quietly isn't, discovered late.

## 2. What this is (and is not)

**Is:** a default Cosmos behavior — every session, Cosmos *observes* whether the
forge's branch protection matches the required policy and, when it does not,
raises a persistent alarm (an open item) that recurs until reconciled. It also
exposes a governance setting (`forge_protection`) so the requirement is
declarative, not tribal knowledge.

**Is not:** the agent applying or removing branch protection. Observe-and-alarm
means the agent *reports* drift; it never mutates forge protection. This is the
deliberate, non-negotiable boundary (see §4).

## 3. The authority boundary (why observe-only)

Branch protection is only meaningful as an *agent-uncircumventable* control if
the authority to set/remove it lives with someone the agent is not. If the
agent could apply the protection, it could also remove it — a lock the agent
installs is a lock the agent can uninstall, which constrains nothing. This is
the Layer J finding: an agent credential with repo-administration is a security
gap, not a capability.

Therefore:

- **The environment (Cosmos) enforces; the agent (model) observes.** Matches the
  tripartite doctrine: Cosmos persists and governs; the model reasons and
  reports.
- **The agent token MUST be scoped without repo-administration.** With no admin,
  the agent physically cannot apply or remove protection — it can only read and
  report. The forge refuses admin calls (HTTP 403).
- **Reconciliation, when automated, is done by a separate Cosmos service
  identity** (a GitHub App installed once by the operator), never by the agent's
  token. That App install is the human bootstrap. This is FUTURE work; it is not
  built by this candidate.

## 4. Day-one default: observe-and-alarm

Out of the box, with no service identity installed and the agent holding no
admin:

1. Each session, Cosmos reads the forge's branch-protection state for `main`
   (read-only) and compares it to the `forge_protection` setting.
2. It classifies the state:
   - `enforced` — protected AND the required `cosmos-certification` check is a
     required status check.
   - `protected-missing-check` — protected but the required check is not required.
   - `unprotected` — no branch protection.
   - `unreachable` — the forge could not be queried (fail-honest, not fail-silent).
3. Any state other than `enforced` (when the setting requires it) surfaces as a
   **persistent open item + a SessionStart binding line**, recurring every
   session, for every agent, until an authority (operator or service identity)
   reconciles it. Nothing auto-clears it except reality changing.

The agent never applies the fix. It makes the gap loud and durable so a human
(or the future service identity) resolves it — "lies cannot persist; only truth
with evidence."

## 5. The setting

`governance/policy/forge-protection.json`:

- `forge_protection`: `required` (default) | `advisory` | `off`.
  - `required` — drift from `enforced` raises an alarm every session.
  - `advisory` — drift is reported once, not persistently.
  - `off` — no observation (explicit opt-out; discouraged).
- `required_check`: the status-check context that must be required
  (default `cosmos-certification`).
- `protected_branch`: default `main`.

The setting is a governed file (edits are a security-policy change).

## 6. Honest boundaries

- Observe-and-alarm **detects and surfaces**; it does not **prevent**. On day one
  an unprotected `main` is loudly flagged, not fixed. Prevention arrives only
  when the operator applies protection (manual) or installs the service identity
  (automated reconciliation) — both authority acts the agent cannot perform.
- The strength of the eventual guarantee rests on the agent token being scoped
  without admin (Layer J). If the agent still holds admin, the *alarm* is honest
  but the *boundary* is not yet real; the status output says so.
- Forge-specific: the checker reads GitHub branch protection here; other forges
  (per `catalogs/forges.json`) would need their own read adapters. Out of scope
  for this candidate beyond GitHub.

## 7. Build scope for this candidate

In scope now: the `forge_protection` setting, a read-only checker, and the
SessionStart observe-and-alarm wiring, verified against the real forge.

Out of scope now (recorded as future): automated reconciliation via a Cosmos
service identity, and multi-forge read adapters.
