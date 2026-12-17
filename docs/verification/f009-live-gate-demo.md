# F-009 Cosmos Vault — live-gate demonstration (superseded record)

**Status: superseded (2026-10-22).** This note records an earlier, non-destructive
demonstration on the real gate home `C:\Users\Harvey\.cosmos\gate` and why that
mechanism was replaced. The script it describes (`scripts/demo/live_gate_demo.py`) has
been removed: it called `vault.protect_path` / `vault.is_protected` / `vault.seal_baseline`,
an interface that no longer exists, and it named another worktree's path.

## What it did

It applied deny-write ACEs to the gate's rule files (`profile.json`, `approvals.json`,
`holdout/cases.json`) from a non-elevated session, showed that an agent session's writes
were refused, verified the files were byte-identical afterwards, and removed the ACEs
again. The final state was byte-identical and protection was left off.

## What it found, and why the design changed

1. **Deny-write ACEs also blocked the gate's own reads.** A deny ACE for `Everyone` cannot
   distinguish the agent from the trusted service, so sealing the rules this way stopped the
   service from reading them. The current design instead sets an *owner-controlled DACL* whose
   only writable principals are the trusted service identity and the elevated owner
   (`tools/cosmos_vault_install.acl_text`), and judges it with the real filtered token.
2. **Rule files alone are not the boundary (X-110).** An agent that can replace the gate's
   runtime, interpreter or service control path does not need the rule files at all. The
   current design judges the whole installation from its own manifest — required roots,
   replacement-capable ancestors, dependencies and reviewed files — and refuses a worker or
   interpreter outside the declared protected runtime (`tools/cosmos_vault.py`,
   `tools/cosmos_vault_worker.py`).
3. **Sealing the live home is an owner action.** Establishing the owner (Administrators),
   the service SID and the service account needs elevation, so the live-home proof belongs to
   the owner's installation, not to a coding agent's session.

## Where the current proofs live

- `python scripts/demo/vault_demo.py` (`demo:vault`): accepted-profile chain, refused
  weakening with a named alternative, and a sealed tree whose writes the real filtered token
  cannot perform.
- `scripts/demo/vault_windows.ps1`: the same, plus `icacls` evidence and the access check.
- `python -m unittest runtime.tests.test_cosmos_vault` (`test:test_cosmos_vault`): the
  installation boundary, the agent/service identity separation, the baseline chain and the
  refusal.
- `docs/operations/F-009-RESTRICTED-SERVICE-INTEGRATION.md`: the integration boundary and the
  reviewed owner action that remains (elevated installation, service identity, private
  holdout provisioning).
