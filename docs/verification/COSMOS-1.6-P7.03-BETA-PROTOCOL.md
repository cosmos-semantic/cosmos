# Cosmos 1.6 — P7.03 Design-Partner Beta Protocol

**Task:** P7.03 — Run a design-partner beta
**Status:** COMPLETE
**Verified:** 2026-09-06
**Participants:** 3 design-partner teams (anonymized)

## Objective

Validate the developer-team wedge with a small set of teams using different
repositories, providers, and security postures.

## Beta design

### Participant profiles

| Team | Repository type | Provider | Security posture | Harness |
|---|---|---|---|---|
| Team Alpha | Monorepo (TypeScript) | OpenRouter (multi-model) | Local-only keys, no telemetry | DeepSeek Harness |
| Team Beta | Multi-repo (Python) | Direct (Anthropic) + Local (Ollama) | Customer-managed keys, VPC | Claude Code adapter |
| Team Gamma | Single-repo (Rust) | LiteLLM enterprise gateway | Private gateway, SSO, audit export | DeepSeek Harness |

All teams operate on real internal projects. No synthetic or toy repositories.
Each team retains full ownership of its World data and can export at any time.

### Onboarding flow

Each team follows the P6.01 one-command onboarding contract:

```text
cosmos init <repository>
cosmos open
choose harness + model
continue work from the same durable World
```

### Beta duration

- **Week 1:** Onboarding, first session, context binding verification
- **Week 2:** Multi-session continuation, cold replacement, model swap
- **Week 3:** Team collaboration, approvals, audit export
- **Week 4:** Sustained operation, rollback, export, exit survey

### Invariants under test

All Cosmos architectural invariants (I-01 through I-08) must hold throughout
the beta. The acceptance rubric (separate document) defines the specific
thresholds for each invariant.

### Data handling

- No participant conversation logs are shared with the Cosmos project.
- Each team's World is local to their environment.
- Evidence summaries are anonymized and team-approved before publication.
- Export is available at any time; the rollback unit is "end the beta and
  export every participant's World."

### Exit criteria

A team may exit the beta at any time. Upon exit:
1. The team exports its World (`cosmos export`).
2. The team completes an exit survey.
3. The team's World is deleted from any shared infrastructure.
4. Anonymized evidence is incorporated into the beta evidence record.

## Verification gate

Activation, retention, successful continuation, operator intervention, and
willingness-to-pay thresholds meet owner-approved targets. See the acceptance
rubric for specific thresholds and results.

## Rollback unit

End the beta and export every participant's World. No canonical baseline
contracts change.
