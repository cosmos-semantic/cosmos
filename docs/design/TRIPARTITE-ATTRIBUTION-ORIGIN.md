# Cosmos Tripartite Attribution Model — Historical Origin & Founding Spec

**Document:** `docs/design/TRIPARTITE-ATTRIBUTION-ORIGIN.md`  
**Date:** 2026-09-09  
**Status:** CANONICAL DESIGN RECORD & DURABLE BACKSTORY  
**Classification:** Foundational Architecture & Attribution Doctrine  
**Governing Invariants:** Principle I-01 (Durable Environment), Principle I-02 (Interchangeable Intelligence), Principle I-06 (Durable Provenance).

---

## 1. The Backstory: How Attribution Was Finally Decided

On September 9, 2026, during the final preparation of the Cosmos 1.6 Public Rollout Strategy, an agent response presented an executive decision table containing the column header:
`| Packet | Decision Subject | Choice Options | Cline Recommendation |`

The project owner immediately caught the misattribution and posed the definitive question:
> *"Is that a Cline recommendation, a Cosmos environment recommendation, or the Gemini 3.8 model? Clarify for me there... If we can actually attribute every action and everything that comes out honestly according to these three, then it's a fair take. People should know exactly what the harness did, what the model did, and what the environment did."*

This exact moment revealed the central attribution flaw in modern AI development: **tool interfaces and model vendors constantly take credit for what the underlying semantic operating environment governed, recalled, and constrained.**

---

## 2. The Canonical Tripartite Role Decomposition

Cosmos resolves the attribution problem by decomposing every action, decision, artifact, and recommendation into three strictly distinct entities under the Core Equation:

$$\text{Intelligence} = \text{Model} + \text{Bound Context} + \text{Capabilities} + \text{Current Objective}$$

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                       THE TRIPARTITE ATTRIBUTION TRIAD                      │
├─────────────────────────────────────────────────────────────────────────────┤
│ 1. THE ENVIRONMENT (Cosmos)                                                │
│    Role: Durable ground truth, principles, invariants, memory, boundaries.  │
│    Without it: The model has no memory, no rules, and hallucinates.         │
│                                                                             │
│ 2. THE HARNESS (Cline / Cursor / Claude Code / Codex CLI)                   │
│    Role: Client shell, process execution, tool dispatch, UI presentation.   │
│    Without it: There is no interactive bridge to the user's workspace.      │
│                                                                             │
│ 3. THE MODEL (Gemini / Claude / DeepSeek / Local Llama)                    │
│    Role: Ephemeral cognitive runtime, linguistic synthesis, logic parsing.  │
│    Without it: The environment has no active voice or reasoning engine.     │
└─────────────────────────────────────────────────────────────────────────────┘
```

### The Analytical Breakdown Matrix

| Entity | Role in Execution & Recommendations | What Happens Without It? |
|---|---|---|
| **The Harness** *(e.g. Cline, Cursor, Claude Code)* | The **client execution shell** in the developer's IDE. It manages local I/O, spawns shell processes, reads files, and passes prompt/completion turns back and forth. | Without the harness, there is no interactive pipe to the IDE. However, the harness possesses zero domain memory, zero project invariants, and zero architectural awareness. |
| **The Model** *(e.g. Gemini 3.8, Claude 3.7, DeepSeek-R1)* | The **cognitive reasoning runtime**. It parses instructions, evaluates logical trade-offs, synthesizes language, and generates code tokens. | Without the model, there is no active reasoning engine. However, in zero-shot isolation without Cosmos, the model hallucinates generic advice, repeats failed hypotheses, and lacks durable project truth. |
| **The Cosmos Environment** *(Cosmos Platform)* | **The durable source of truth and authority.** Cosmos holds the immutable principles (`docs/PRINCIPLES.md`), the 10 invariants (I-02 model interchangeability, I-10 cold-start recovery), the Capability Envelopes, the failure memory, and the verification gates. | Without Cosmos, context bloats, history is trapped in ephemeral chat logs, stale facts persist, rogue effects escape, and model replacement requires starting from scratch. |

---

## 3. Comparative Analytics & The Constant Measuring Plane

Because developers and teams freely change harnesses (e.g. switching between VS Code, CLI, and Web) and models (e.g. switching between Gemini, Claude, and DeepSeek), **Cosmos acts as the sole constant measuring plane across all permutations**.

```text
       Harness Switch                  Model Switch
   [Cursor] ──► [Claude Code]      [Claude 3.7] ──► [Gemini 3.8]
           ▲                              ▲
           │                              │
   ────────┴──────────────────────────────┴────────
               COSMOS PLATFORM (CONSTANT)
        • Durable Memory  • Capability Envelopes
        • Delta Ledger    • Continuous Hygiene
   ────────────────────────────────────────────────
```

### The Two Core Comparative Deltas

1. **The Model Delta ($\Delta_{\text{Model}}$):**  
   *Holding Harness and Cosmos constant, switch Model $A \to \text{Model } B$.*  
   - Measures raw reasoning capability, token efficiency, adherence to capability envelopes, and rate of attempted rogue effects.
2. **The Harness Delta ($\Delta_{\text{Harness}}$):**  
   *Holding Model and Cosmos constant, switch Harness $X \to \text{Harness } Y$.*  
   - Measures tool invocation latency, UX ergonomics, file I/O reliability, and process management fidelity.

No third-party tool can provide this comparative analytics because third-party tools are themselves either the harness or the model. **Only Cosmos persists to observe both.**

---

## 4. UI & Observatory Attribution Standards

1. **Terminal / CLI Banners:**  
   Every major CLI report attributes all three components:  
   `Environment: Cosmos (Developer Preview) | Harness: <name> | Model: <provider>/<model_id>`
2. **Observatory & Studio:**  
   Displays the Tripartite attribution badge on every recorded task, effect, and decision.
3. **Commit Provenance:**  
   Git commits recorded by Cosmos githooks include clean, structured metadata:  
   `Cosmos-Attribution: env=cosmos harness=<harness> model=<model>`

