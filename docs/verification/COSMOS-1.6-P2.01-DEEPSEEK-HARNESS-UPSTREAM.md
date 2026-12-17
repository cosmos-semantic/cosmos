# Cosmos 1.6 P2.01 — DeepSeek Harness Upstream Verification

**Task:** P2.01 — Pin and reproduce upstream DeepSeek Harness

**Verdict:** COMPLETE

**Date:** 2026-09-04

The reference kernel is pinned at commit `d347e703908d0406b7a7ef80e3a0e594d86b2215`, tree `699dd8bb33bd13fddca68f39e6544bb272c39275`, package version `0.1.3-alpha.1`. The Git commit is not signed, and no signed-upstream claim is made.

`integrations/deepseek-harness/UPSTREAM.lock.json` records the exact Git identity, source archive SHA-256 and size, Node/pnpm requirements, MIT license, SBOM configuration, re-review date, and hashes/sizes for both dependency locks, workspace/package manifests, license, third-party notices, safety notice, and vendored-source inventory.

The Cosmos reproduction script was executed end to end in a new clean checkout outside the user profile. It:

- fetched only the pinned commit and checked out its detached tree;
- verified every critical file;
- installed all 273 workspaces using pnpm 11.7.0 and `--frozen-lockfile --ignore-scripts`;
- passed upstream `verify-third-party-notices`;
- completed the full host, client, and web build;
- left tracked upstream source unchanged; and
- generated a CycloneDX 1.6 lockfile SBOM containing 1,330 components and 1,331 dependency relationships.

The generated 1,032,311-byte SBOM had SHA-256 `20a7ce7fdc9725da22a6ec36a8de1ec5ee3a38d078664efac91aff5602afed2b`; the durable summary is `docs/verification/evidence/deepseek-harness-p2.01-reproduction.json`. The generated SBOM itself remains a build artifact because its metadata is run-specific and it can be regenerated from the pinned closure.

An initial audit build inside the user profile exposed ambient PostCSS configuration discovery. The documented/scripted clean-path requirement prevents this host contamination; the subsequent manual clean-path build and the independent end-to-end script run both passed.

Focused metadata tests verify immutable identities, critical-file coverage, byte-identical preserved license text, reproduction evidence, non-floating fetch/install behavior, and the experimental/non-authority boundary.

P2.01 is complete. P2.02 is the only next approved Task.
