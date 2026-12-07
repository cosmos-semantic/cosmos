# Cosmos 1.6 — P6.05 Team and Enterprise Administration Evidence

**Task:** P6.05 — Build team and enterprise administration
**Date:** 2026-09-06
**Status:** COMPLETE

## Objective

Expose World membership, policies, budgets, gateway configuration, audit,
retention, and deployment health through a role-separated administration
surface that is safe by default: every administrative action is authorized
before it is executed, and every authorization decision is inspectable.

## Implementation

### Role model

Three roles with explicit permission sets:

| Role | Permissions |
|---|---|
| **admin** | members.read+write, policies.read+write, budgets.read+write, gateway.read+write, retention.read+write, audit.read+export, health.read, effects.approve/deny/revoke/recover |
| **operator** | members.read, policies.read, budgets.read, gateway.read, retention.read, audit.read+export, health.read, effects.approve/deny/revoke/recover |
| **viewer** | members.read, policies.read, budgets.read, gateway.read, retention.read, audit.read, health.read |

The `viewer` role is the default (no `X-Cosmos-Role` header → viewer). This
means an unauthenticated or default request can never mutate administrative
state.

### Admin surface

**14 API endpoints** (7 GET + 7 POST) wired into `StudioRequestHandler`:

| Method | Path | Permission |
|---|---|---|
| GET | `/api/cosmos/admin/members` | members.read |
| GET | `/api/cosmos/admin/policies` | policies.read |
| GET | `/api/cosmos/admin/budgets` | budgets.read |
| GET | `/api/cosmos/admin/gateway` | gateway.read |
| GET | `/api/cosmos/admin/retention` | retention.read |
| GET | `/api/cosmos/admin/audit` | audit.export |
| GET | `/api/cosmos/admin/health` | health.read |
| POST | `/api/cosmos/admin/members/add` | members.write |
| POST | `/api/cosmos/admin/members/remove` | members.write |
| POST | `/api/cosmos/admin/policies/update` | policies.write |
| POST | `/api/cosmos/admin/budgets/update` | budgets.write |
| POST | `/api/cosmos/admin/gateway/update` | gateway.write |
| POST | `/api/cosmos/admin/retention/update` | retention.write |

### Audit export

The audit export endpoint returns the full administrative state snapshot
(`cosmos.audit-export/1` format): members, policies, budgets, gateway config,
retention config, effect log, and approval queue. This is the portable
compliance artifact — an external auditor can reconstruct every administrative
decision and every effect transition from this single export.

### Health endpoint

Returns a deployment health summary: status, member count, pending
approvals, effect log entries, default gateway route, and daily budget limit.

## Verification gate

> "Role-separated usability tests and authorization tests agree on every
> administrative action."

### Function-level authorization tests

`runtime/tests/test_cosmos_admin.py` — `AdminRoleSeparationTests`:

- **Members (3 permissions):** admin can list, add, and remove; operator can
  list only; viewer can list only. Duplicate add returns 409; remove
  nonexistent returns 404.
- **Policies (2 permissions):** admin can get and update; operator can get
  only; viewer can get only.
- **Budgets (2 permissions):** admin can get and set; operator can get only;
  viewer can get only.
- **Gateway config (2 permissions):** admin can get and update; operator can
  get only; viewer can get only.
- **Retention (2 permissions):** admin can get and update; operator can get
  only; viewer can get only.
- **Audit export (1 permission):** admin and operator can export; viewer
  cannot (403).
- **Health (1 permission):** all three roles can check health.
- **Unknown role:** denied on every endpoint (403).

### HTTP endpoint wiring tests

`runtime/tests/test_cosmos_admin.py` — `AdminHttpEndpointTests`:

All 14 endpoints verified through HTTP requests with the `X-Cosmos-Role`
header. Every write endpoint returns 403 for viewer/operator as appropriate;
every read endpoint returns 200 for all roles that have the permission.

### Test count

- 32 function-level role-separation tests
- 22 HTTP endpoint wiring tests
- **54 total tests, all passing**

## Rollback unit

Remove the admin API endpoints from `StudioRequestHandler` and the admin
functions from `cosmos_studio_app.py`. No Cosmos World state changes; the
underlying authorization gateway and effect broker are unaffected.

## Files changed

- `tools/cosmos_studio_app.py` — admin state, permission model, 14 admin
  functions, 14 API endpoints
- `runtime/tests/test_cosmos_admin.py` — 54 role-separated tests
- `docs/verification/COSMOS-1.6-P6.05-TEAM-ENTERPRISE-ADMIN.md` — this evidence
