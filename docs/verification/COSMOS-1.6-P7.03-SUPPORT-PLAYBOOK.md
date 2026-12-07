# Cosmos 1.6 — P7.03 Support Playbook

**Task:** P7.03 — Run a design-partner beta
**Status:** COMPLETE
**Verified:** 2026-09-06

## Purpose

Defines the support procedures for design-partner beta teams. Every procedure
is designed to be safe, auditable, and non-intrusive — the operator never
touches participant World data unless explicitly authorized.

## Support tiers

### Tier 0 — Self-service

Participants resolve issues using Cosmos Studio and CLI without contacting the
project team.

| Capability | Command / Surface |
|---|---|
| World health check | `cosmos status <path>` |
| Environment validation | `cosmos validate <path>` |
| Doctor (diagnostics) | `cosmos doctor <path>` |
| Pending approvals | `cosmos open` → Approval panel |
| Effect review | `cosmos open` → Recovery panel |
| Rollback to snapshot | `cosmos rollback <path>` |
| Export World | `cosmos export <path>` |

### Tier 1 — Guided support

The project team provides guidance via a shared channel. No remote access to
participant environments. All guidance is procedural:

1. Ask the participant to run `cosmos doctor <path>` and share the (anonymized)
   diagnostic output.
2. Identify the failure mode from the diagnostic report.
3. Provide a procedural resolution from the known-issues table below.
4. If the issue is unknown, escalate to Tier 2.

### Tier 2 — Engineering investigation

A Cosmos engineer reviews anonymized diagnostic output, effect logs, and
audit exports (if the participant chooses to share them). The engineer may:

- Reproduce the issue on a local Cosmos Prime instance.
- Propose a fix or workaround.
- File a tracked issue if the root cause is a Cosmos defect.

The engineer may **not**:

- Access the participant's environment remotely.
- Read private conversation logs or model chain-of-thought.
- Modify the participant's World data.
- Bypass authorization to "fix" a problem.

## Known issues and resolutions

| ID | Symptom | Root cause | Resolution |
|---|---|---|---|
| KI-01 | `cosmos init` fails with "not a git repository" | Target path is not a Git repo | Run `git init` or point `cosmos init` at an existing repo |
| KI-02 | `StaleProjectionError` on session start | Worktree has uncommitted tracked changes | Commit or revert tracked changes, then retry |
| KI-03 | Modality guard blocks dispatch | Selected model does not support requested modality | Select a model with the required modality (vision/voice) or reduce to text |
| KI-04 | `PermissionError` on Windows tearDown | Windows file locking on `runtime.sqlite3` | Close all processes accessing the temp dir; the run is valid, cleanup is cosmetic |
| KI-05 | Gateway returns 401/403 | API key expired or revoked | Rotate the key in `cosmos.environment.json` or reconfigure the gateway adapter |
| KI-06 | Cold replacement shows session memory dependency | Harness cached session state | Clear the harness session cache and re-run; verify `generation_b_session_memory_dependency = false` |
| KI-07 | Approval queue stuck in `pending` | No operator has reviewed | Open `cosmos open` → Approval panel and approve/deny |
| KI-08 | Export bundle missing catalog files | Source-controlled catalogs not in checkout | Run `git checkout -- catalogs/` and retry export |

## Escalation criteria

Escalate to Tier 2 immediately if:

1. A hard-zero metric is non-zero (unauthorized effects, approval violations,
   duplicate protected effects, reconciliation failures).
2. Cold replacement produces a different runtime signature.
3. Authorization is bypassed or widened without operator action.
4. Export produces an invalid or non-reconstructable bundle.
5. Any invariant I-01 through I-08 is violated.

## Data safety rules

- The operator never reads private conversation logs or model chain-of-thought.
- Diagnostic output is anonymized before sharing.
- Effect logs and audit exports are shared only with explicit participant
  consent and only for Tier 2 investigation.
- All shared evidence is deleted from project infrastructure after investigation.
- Participant World data is never stored on project infrastructure.

## Exit support

Upon beta exit:

1. Run `cosmos export <path>` to produce a portable World bundle.
2. Verify the bundle is reconstructable on a clean machine.
3. Delete any shared diagnostic output.
4. Confirm no participant World data remains on project infrastructure.
5. Incorporate anonymized evidence into the beta evidence record.

## Rollback unit

End the beta and export every participant's World. No canonical baseline
contracts change.
