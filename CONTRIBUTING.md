# Contributing to Cosmos Platform

Thank you for your interest in contributing to **Cosmos Platform**!

Cosmos is a Semantic Operating Environment for Interchangeable Intelligence. Our community principles prioritize:
1. **Durable ground truth over conversational memory.**
2. **Deterministic execution over speculative drift.**
3. **Evidence before claims.**
4. **Proportional, risk-adaptive verification.**

---

## 1. Development Workflow

### Requirements:
- Python 3.10+ (tested through Python 3.14).
- Git.

### Quickstart:
```bash
git clone https://github.com/cosmos-semantic/cosmos.git
cd Cosmos

# Run unit and regression test suite
python -m unittest discover -s runtime/tests

# Validate the environment pack
python -m tools.cosmos validate .

# Run continuous hygiene & certification checks
python -m tools.cosmos hygiene --deep
```

---

## 2. Four Change Classes

All contributions to Cosmos fall into one of four governed change classes:
- **Class A (Implementation Improvement):** A cleaner, more performant, or safer internal way of satisfying existing behavior.
- **Class B (Scope-Preserving Bug Fix):** Repairing defects, edge cases, or broken tests without altering architecture.
- **Class C (Capability Expansion):** Genuinely new capabilities or functional expansion (requires prior discussion and review).
- **Class D (Scope Reduction):** Weakening invariants or security boundaries (strictly scrutinized; avoid unless justified).

---

## 3. Contribution Guidelines

1. **Keep dependencies minimal:** Core runtime code must remain lightweight with zero unnecessary external dependencies.
2. **Preserve model vendor neutrality:** Do not tie core features to proprietary vendor prompt formats or single model APIs.
3. **Include tests:** Every pull request fixing a bug or adding a capability must include unit tests under `runtime/tests/`.
4. **Pass all checks:** CI must pass completely green before merging.
