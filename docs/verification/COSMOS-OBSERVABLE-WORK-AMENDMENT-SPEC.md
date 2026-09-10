# Cosmos — Observable Work / Progress Visibility Amendment

## Intent

When an agent performs substantial multi-step work inside a Cosmos world, the user should be able to **see the plan and follow its progress while the work is happening**.

The principle is:

> **Make the work observable using the best capabilities available in the current environment.**

Cosmos should define the expected behavior, **not prescribe a particular interface or implementation**.

## Required Behavior

When undertaking work that has a meaningful plan, multiple tasks, phases, or sub-atomic steps, an agent should, wherever the environment permits:

1. **Expose the working plan** so the user can see the tasks or steps the agent intends to execute.
2. **Represent the current state of those tasks** as work progresses.
3. **Update that representation during execution**, rather than only reporting the result after everything is finished.
4. Clearly distinguish, where practical, between states such as:

   * not started
   * in progress
   * completed
   * blocked/failed
5. Keep the visible representation **synchronized with the actual work**. A task should not be represented as complete until it is genuinely complete.
6. Adapt the presentation to the capabilities of the environment in which the agent is operating.

## Environment-Adaptive Presentation

Cosmos does **not** require a specific canvas, widget, file format, UI framework, or visual design.

The agent should intelligently discover and use the best mechanism already available to it.

For example, depending on the host environment, this could be:

* a native task/progress pane;
* an interactive checklist or canvas;
* a planning widget;
* a structured task list;
* an existing host-provided planning or todo tool;
* a Markdown checklist;
* a temporary progress artifact or text file;
* terminal-visible progress;
* another appropriate mechanism available in that environment.

If sophisticated native tooling exists, the agent should prefer it rather than recreating a weaker version of the same capability.

If only basic tooling exists, a simple representation such as:

```text
Plan
[x] Inspect existing architecture
[x] Identify affected components
[~] Implement required changes
[ ] Run verification
[ ] Validate against original plan
```

is sufficient.

The **behavior is portable; the presentation is environment-dependent.**

## Progressive Enhancement

Agents should use the **richest appropriate native capability available without making the work dependent upon that capability**.

A Cosmos world must therefore remain functional in environments ranging from a basic terminal to an IDE or agent host with sophisticated interactive planning interfaces.

Lack of a graphical canvas must never prevent the work from proceeding.

## Proportionality

Observable planning should be proportional to the work.

A trivial, single-action operation should not require an artificial multi-step plan merely to satisfy this principle.

Conversely, substantial work should not be hidden behind vague status messages when meaningful progress information can reasonably be exposed.

The agent should exercise judgment.

## Relationship to Sub-Atomic Planning

This requirement does **not** introduce another planning system.

Where Cosmos already causes work to be decomposed into phases, tasks, or sub-atomic units, the observable representation should surface that existing decomposition where appropriate.

In other words:

> **Do not create a second plan merely for display. Expose the real plan being executed.**

Changes to that plan during execution should, where practical, also become visible.

## Architectural Constraint

This specification intentionally does **not** determine whether this capability belongs as a skill, world rule, protocol, tool abstraction, artifact, interface, or another existing Cosmos construct.

The implementation agent must first inspect the existing Cosmos architecture, conventions, governing documents, and precedents and determine the correct architectural home.

**Do not create a new subsystem merely because this specification uses terms such as "planning," "progress," or "observable work."** Reuse and extend existing Cosmos mechanisms wherever they already express the required concept.

## Acceptance Principle

An implementation satisfies this amendment when an agent undertaking meaningful multi-step work can intelligently answer:

> **“What mechanism does this environment give me for making my actual plan and current progress visible to the user?”**

…and then uses the best appropriate mechanism available.

The invariant Cosmos establishes is therefore not **“show a canvas.”**

It is:

> **Plan the work. Do the work. Make the work observable. Adapt the presentation to the world in which you are operating.**
