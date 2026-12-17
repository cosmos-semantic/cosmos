# Cosmos 1.6 P1.02 — Harness Contract Verification

**Task:** P1.02 — Specify the Harness Contract

**Verdict:** COMPLETE

**Date:** 2026-09-04

`spec/execution-stack/HARNESS-CONTRACT.md` defines 82 uniquely numbered normative requirements across negotiation/authority, intake/context, tool presentation, normalized events, cancellation/quiescence, checkpoints, resume/replacement, result handoff, completion, and candidate-only learning.

The contract includes:

- HarnessDescriptor, start request/receipt, checkpoint, result, event, and error shapes;
- a normalized invocation state machine distinct from canonical Task state;
- recovery semantics that distinguish retry, rebind, reauthorization, reconciliation, and operator action;
- portable replay and cross-harness replacement rules;
- 45 negative conformance cases reserved for P1.05 serialization; and
- concrete mappings for DeepSeek Harness, Claude Code, and Codex using published upstream surfaces and explicitly recording their gaps.

Focused contract tests prove all HC-001–HC-082 requirements exist exactly once, the 45-case range is complete, all three upstream mappings exist, and non-authority/continuity/quiescence boundaries are present.

```text
Ran 5 focused tests — OK
```

P1.02 is complete. P1.03 is the only next approved Task.
