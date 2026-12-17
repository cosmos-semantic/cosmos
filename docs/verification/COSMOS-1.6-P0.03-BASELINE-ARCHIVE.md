# Cosmos 1.6 P0.03 — Cosmos 1.5 Archive and Rollback Verification

**Task:** P0.03 — Establish the immutable 1.5 baseline archive and rollback contract

**Verdict:** COMPLETE

**Date:** 2026-09-04

## Preserved identities

- Certified release tag: `cosmos-v1.5.0`
- Certified release commit: `9a2d9df2325048dbe91bd12b2efd5800112617ea`
- Certified release tree: `99e82e5e4fc90e0da5e872ff26b7f796e149cf25`
- Architecture-freeze commit: `8cbfe9c397a5ce155673d967bdea578260114763`
- Architecture-freeze tree: `d438d5488c325d54bb62a4c3bf207f3d271b9a4d`
- Last committed compatible 1.5-family instrumentation before 1.6: `68d2c9813ea6c424fde928b0a6203aa3c2dbebe9`

The release identity and architecture-freeze identity remain distinct and immutable.

## Archive evidence

The repository now contains:

- an annotated release tag;
- a complete-history offline Git bundle;
- a deterministic source archive;
- a SHA-256 inventory of all 265 release files;
- checksums for release assets and evidence;
- a hash-locked, offline Linux/Python 3.12 validation wheelhouse;
- an SPDX dependency SBOM and third-party notice;
- certification and reconstruction indexes;
- an additive archive verifier and archive builder.

`tools/verify_cosmos15_release_archive.py --clean-checkout` initialized an empty repository, fetched only from the offline bundle, checked out the release tag detached, proved the exact commit/tree and a clean checkout, and passed the 1.5 frozen-core verifier.

The source archive SHA-256 is `5a1c29c84e91aa26b606651aec3ae8f5b28f21e5212f4b28ee5a1349c8a159bb`.

## Certified execution evidence

The release commit passed all four Linux/Python 3.12 CI families when certified:

- Cosmos 1.5 Validation: <https://github.com/Mbuso-Harvey/Cosmos/actions/runs/33549140289>
- Runtime Validation: <https://github.com/Mbuso-Harvey/Cosmos/actions/runs/33549139853>
- Phase 8 Validation: <https://github.com/Mbuso-Harvey/Cosmos/actions/runs/33549139823>
- Phase 9 Validation: <https://github.com/Mbuso-Harvey/Cosmos/actions/runs/33549139989>

The frozen 1.5 suite is not retroactively represented as Windows-certified. A clean Windows run executed 193 tests and encountered 82 SQLite-handle cleanup errors. The core verifier passed. This is recorded as a frozen-release platform limitation, not hidden or repaired under the 1.5 identity.

## Rollback evidence

`tools/cosmos15_world_recovery.py drill` used the Developer Cosmos Phase 8 proof World and the actual 1.5 runtime schema. It:

1. created representative durable Task state;
2. backed up live SQLite state through the SQLite online backup API;
3. captured file, canonical graph, schema DDL, table-row, and row-content digests;
4. verified SQLite integrity and foreign keys;
5. simulated a post-migration mutation in a separate live copy;
6. restored the pre-migration snapshot into a new directory;
7. proved the restored state matched the pre-migration state; and
8. proved the mutated live copy was not overwritten.

The recorded graph digest is `c7a8f05ca6c2436181c38bd1f011e0bf8bf0dcb79abe19717b4e24fdb6266b05`. The recorded SQLite schema digest is `f7e255b99100b65efc5d5e331c74df4706c912044b1d06df605af1f96888c44c`.

## Known publication limitation

No owner cryptographic signing identity is configured locally. The tag is annotated and the complete source is protected by Git commit/tree identities, an offline bundle, and SHA-256 inventories. It must not be described as an owner-signed public release until it is published through a protected channel with an owner-controlled signing identity.

## Gate conclusion

Cosmos 1.5 can be identified, reconstructed offline, verified against its frozen architecture, and restored as a compatible pre-migration World into a new copy. P0.03 is complete. P0.04 is the only next approved Task.
