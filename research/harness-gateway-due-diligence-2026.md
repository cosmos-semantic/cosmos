# Cosmos 1.6 Harness and Gateway Due Diligence

**Task:** P0.04 — Complete upstream and license due diligence

**Review date:** 2026-09-04

**Decision owner:** Cosmos owner

**Scope:** DeepSeek Harness, Claude Code, Free Claude Code, OpenRouter, LiteLLM, Ollama, LM Studio, and llama.cpp

This is engineering and product due diligence based on primary sources. It is not legal advice. Commercial redistribution, managed gateway resale, and enterprise contractual terms require counsel review before launch.

## Decision

DeepSeek Harness is approved as Cosmos 1.6's **first reference orchestration kernel**, not as Cosmos's foundation or durable authority. It must remain pinned, isolated, plugin/adapter-integrated, replaceable, and subordinate to the Cosmos Effect Broker. No strategic fork is approved.

Claude Code is an external proprietary compatibility profile. Free Claude Code is an experimental research adapter. OpenRouter is an optional BYOK gateway. Direct-provider and local routes remain first-class. Ollama is the preferred high-level local route and llama.cpp the preferred low-level controlled route. LiteLLM requires a separate security qualification before support. LM Studio is user-installed and user-licensed only.

## Risk scale

- **Low:** stable enough for the declared narrow use with ordinary pinning and conformance.
- **Medium:** usable behind an adapter with explicit limitations and recurring review.
- **High:** not acceptable as an enterprise default or authority boundary without additional contractual or security controls.

## Dependency findings

### DeepSeek Harness

- **License:** MIT, with required copyright/license notice preservation and separate third-party notices. [License](https://github.com/deepseek-ai/deepseek-harness/blob/master/LICENSE) · [Third-party notices](https://github.com/deepseek-ai/deepseek-harness/blob/master/THIRD_PARTY_NOTICES.md)
- **Maturity/API:** Explicit developer preview; compatibility-breaking changes are expected. Its Cordis architecture exposes models, tools, skills, sessions, sandboxes, storage, loops, scheduling, and UI as plugins. External pull requests are not presently accepted; discussion and independently published plugins are preferred. [Repository](https://github.com/deepseek-ai/deepseek-harness) · [Contribution policy](https://github.com/deepseek-ai/deepseek-harness/blob/master/CONTRIBUTING.md) · [Plugin registry API](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/cordis-api/registry.md)
- **Security:** Upstream says it has not undergone a security audit, is not production-ready, can execute generated commands, and can load privileged plugins. It must never be the sole security boundary. [Safety notice](https://github.com/deepseek-ai/deepseek-harness/blob/master/SAFETY.md)
- **Risk:** High as a production core; Medium as a reference kernel.
- **Disposition:** Approved behind a Cosmos-owned adapter. Pin exact commit/checksums; allowlist plugins; isolate execution; preserve all authority in Cosmos. Fork only after a separate owner decision proving that a required seam cannot be supplied through an adapter/plugin or upstream contribution.

### Claude Code

- **License/terms:** Proprietary and all rights reserved. The binary must remain unmodified. Product hosting/preinstallation is governed by Anthropic commercial terms; customer authentication and billing boundaries must be preserved. [License](https://github.com/anthropics/claude-code/blob/main/LICENSE.md) · [Legal and compliance](https://code.claude.com/docs/en/legal-and-compliance)
- **Maturity/API:** Mature vendor product with supported MCP, hooks, plugins, settings, and gateway surfaces. Public CLI internals are not an open compatibility contract. [Repository](https://github.com/anthropics/claude-code) · [Gateway documentation](https://code.claude.com/docs/en/llm-gateway)
- **Security:** Provides permissions, sandboxing, trust checks, working-directory controls, and vulnerability reporting. Anthropic does not security-audit arbitrary third-party MCP servers, and noninteractive operation changes the trust posture. [Security documentation](https://code.claude.com/docs/en/security) · [Security policy](https://github.com/anthropics/claude-code/blob/main/SECURITY.md)
- **Risk:** Medium integration risk; High licensing/control risk if treated as Cosmos's core.
- **Disposition:** External unmodified connector only; user-owned authentication/BYOK; no consumer-token pooling, binary modification, undocumented-internal dependency, or implied endorsement.

### Free Claude Code

- **License:** MIT for the proxy project only; it grants no rights over Claude Code, model weights, provider services, or credentials. [License](https://github.com/Alishahryar1/free-claude-code/blob/main/LICENSE)
- **Maturity/API:** Active proxy covering many providers and clients, with heuristic/protocol-translation risk. No formal releases were published at review time, while installation consumed moving branch content. [Repository](https://github.com/Alishahryar1/free-claude-code) · [Architecture](https://github.com/Alishahryar1/free-claude-code/blob/main/ARCHITECTURE.md) · [Releases](https://github.com/Alishahryar1/free-claude-code/releases)
- **Security:** No project security policy was published at review time. The proxy handles valuable provider credentials and a broad changing protocol surface. [Security page](https://github.com/Alishahryar1/free-claude-code/security/policy)
- **Risk:** High.
- **Disposition:** Experimental research/compatibility adapter only. Pin and hash a reviewed commit; bind locally; use BYOK; sandbox; independently test streaming, tools, errors, cancellation, and credential leakage. Never install from a moving branch in production.

### OpenRouter

- **License/terms:** Proprietary hosted service. Open SDK licenses do not override service terms. Current terms restrict resale/competing-service use; underlying provider/model terms also apply. [Terms](https://openrouter.ai/terms)
- **Maturity/API:** Mature OpenAI-compatible routing/failover service, but models/providers may change. SDK stability differs by language/version. [API overview](https://openrouter.ai/docs/faq)
- **Security/privacy:** Content logging is opt-in and Zero Data Retention routing is available, but actual handling depends on the selected downstream provider. [Data collection](https://openrouter.ai/docs/guides/privacy/data-collection) · [ZDR](https://openrouter.ai/docs/guides/features/zdr)
- **Risk:** Medium technical; High commercial until a managed-resale agreement exists.
- **Disposition:** Optional BYOK/customer-owned gateway. Enforce provider/privacy allowlists, record the actual provider/model route, and retain direct/local alternatives. No pooled-credit resale without written permission.

### LiteLLM

- **License:** Open-core. Code outside `enterprise/` is MIT; the enterprise directory is separately licensed. [License](https://github.com/BerriAI/litellm/blob/main/LICENSE)
- **Maturity/API:** Broad active proxy with a large provider/plugin surface and corresponding churn. Contributions use a CLA and substantial testing. [Repository](https://github.com/BerriAI/litellm) · [Contributing](https://github.com/BerriAI/litellm/blob/litellm_internal_staging/CONTRIBUTING.md)
- **Security:** Published security program and advisories. PyPI versions 1.82.7 and 1.82.8 were reported compromised in 2026, followed by containment changes; recent advisories also cover high-impact proxy flaws. [Security policy](https://github.com/BerriAI/litellm/security/policy) · [Advisories](https://github.com/BerriAI/litellm/security/advisories) · [Incident record](https://github.com/BerriAI/litellm/issues/24518)
- **Risk:** High at this review date.
- **Disposition:** Not a 1.6 default. Optional self-hosted profile only after security qualification, exact image digest, provenance/SBOM verification, affected-version denylist, authentication, least privilege, and restricted ingress/egress.

### Ollama

- **License:** MIT runtime; every model has a separate license. [License](https://github.com/ollama/ollama/blob/main/LICENSE)
- **Maturity/API:** Established local runtime. Native API is intended to remain backward compatible but is not strictly versioned; OpenAI compatibility implements a documented subset. [API introduction](https://docs.ollama.com/api/introduction) · [OpenAI compatibility](https://docs.ollama.com/api/openai-compatibility)
- **Security:** Loopback binding is the default; operators can broaden network exposure and origins. [Networking FAQ](https://docs.ollama.com/faq) · [Security policy](https://github.com/ollama/ollama/security/policy)
- **Risk:** Medium.
- **Disposition:** Preferred high-level local adapter. Pin release and model digest; test only used endpoints; default to loopback; require authenticated TLS and isolation for remote/multi-tenant use.

### LM Studio

- **License:** Desktop application is proprietary and limited to personal/internal business use; redistribution, modification, service-bureau/SaaS operation, and unsupported integration are restricted. Official SDKs are separately MIT. [Application terms](https://lmstudio.ai/app-terms) · [Python SDK license](https://github.com/lmstudio-ai/lmstudio-python/blob/main/LICENSE)
- **Maturity/API:** Published REST API, OpenAI/Anthropic compatibility, changelog, and versioned SDKs. [REST API](https://lmstudio.ai/docs/developer/rest) · [API changelog](https://lmstudio.ai/docs/developer/api-changelog)
- **Security:** API authentication is configurable rather than universally on by default; network exposure, CORS, and MCP access require operator care. [Quickstart](https://lmstudio.ai/docs/developer/rest/quickstart) · [Server settings](https://lmstudio.ai/docs/developer/core/server/settings)
- **Risk:** Medium; High if bundled or operated as Cosmos SaaS.
- **Disposition:** User-installed/user-licensed connector through documented APIs only. Do not redistribute or operate the desktop application as a service. Require authentication off-loopback.

### llama.cpp

- **License:** MIT runtime; model weights are separately licensed. [License](https://github.com/ggml-org/llama.cpp/blob/master/LICENSE)
- **Maturity/API:** Mature, high-velocity project. Public C API follows a release policy; HTTP compatibility is narrower and internal tool endpoints may change. [Release policy](https://github.com/ggml-org/llama.cpp/blob/master/docs/release.md) · [Server documentation](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md)
- **Security:** Volunteer reasonable-effort model. Upstream recommends sandboxing untrusted models, verifying hashes, encrypting transport, and explicit tenant isolation; it discourages exposing server/RPC/router/MCP functionality to untrusted networks. [Security policy](https://github.com/ggml-org/llama.cpp/blob/master/SECURITY.md)
- **Risk:** Medium as a local engine; High as a raw multi-tenant server.
- **Disposition:** Preferred low-level local engine behind a Cosmos-owned authenticated TLS sidecar. Pin release and exact model hash; isolate per tenant/process; avoid undocumented tool/router/RPC/MCP features.

## Mandatory integration promotion gate

Every harness, gateway, local runtime, model package, or plugin must have:

1. exact version, commit, image, or model digest;
2. immutable dependency lock, checksums, SBOM, license, and third-party notices;
3. protocol conformance for streaming, tools, cancellation, usage, errors, and malformed input;
4. untrusted-input sandbox, secret-leak, and network-egress tests;
5. proof that no upstream can bypass the Cosmos Effect Broker or create authority;
6. failover, replay, idempotency, and cold-replacement tests;
7. terms/privacy snapshot, review owner, and expiry/re-review date;
8. an exit path that preserves the World if the integration is removed.

## Fork policy

No upstream fork is approved by default. A fork requires a separate decision stating the missing seam, failed adapter/plugin/upstream-contribution alternatives, exact upstream identity, license inventory, security patch SLA, long-term rebase owner/budget, and exit path.

## Commercial red lines

- No pooled Claude consumer credentials or modified Claude Code.
- No managed OpenRouter resale without written contractual permission.
- No LM Studio desktop redistribution or SaaS operation.
- No assumption that an MIT runtime also licenses models, trademarks, hosted services, or credentials.
- No third-party session log, gateway log, or model memory becomes Cosmos durable authority.

## Re-review policy

Re-run this review before pinning any dependency, when a license/terms/security notice changes, after a critical advisory, and at least every 90 days while an integration is Supported or Certified.
