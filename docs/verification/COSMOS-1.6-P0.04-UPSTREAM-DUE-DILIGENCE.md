# Cosmos 1.6 P0.04 — Upstream and License Due Diligence Verification

**Task:** P0.04 — Complete upstream and license due diligence

**Verdict:** COMPLETE

**Date:** 2026-09-04

## Gate evidence

The canonical review in `research/harness-gateway-due-diligence-2026.md` records, from primary sources, the license/terms, release maturity, contribution model, API/plugin stability, security posture, production risk, permitted Cosmos use, fork implications, and commercial red lines for:

- DeepSeek Harness;
- Claude Code;
- Free Claude Code;
- OpenRouter;
- LiteLLM;
- Ollama;
- LM Studio; and
- llama.cpp.

MIT, open-core, proprietary application, and proprietary hosted-service boundaries are explicitly separated. Model licenses remain separately governed. Experimental and developer-preview dependencies are labeled as such.

## Owner decision applied

After review, the owner-approved recommendation is adopted:

- DeepSeek Harness is the first reference kernel, behind a pinned Cosmos adapter and never as durable authority.
- Claude Code remains an unmodified external compatibility connector.
- Free Claude Code remains Experimental.
- OpenRouter is optional BYOK; direct/local routing remains first-class.
- LiteLLM is not a default and requires a later security qualification.
- Ollama and llama.cpp are the preferred high- and low-level local routes.
- LM Studio is user-installed and user-licensed only.
- No strategic fork is approved.

## Gate conclusion

Every in-scope upstream has a primary-source license/terms record and risk classification. Proprietary and experimental limitations are explicit. P0.04 is complete. P0.05 is the only next approved Task.
