# Cosmos Universe and World Model

**Status:** Canonical terminology and conceptual model for Cosmos 1.5  
**Scope:** Naming, hierarchy, and presentation. This document does not introduce a new runtime primitive, storage boundary, or version.

## Purpose

Cosmos uses the words *Cosmos*, *world*, and *environment* in several places. As Cosmos began operating against real external projects, presenting several worlds exposed an ambiguity: the product itself, the self-hosting Cosmos environment, the aggregate view of all environments, and a project-specific Developer environment could all be read as "Cosmos."

This document fixes that vocabulary.

## Canonical hierarchy

```text
Cosmos 1.5
└── Universe
    ├── Cosmos Prime
    ├── Personal Cosmos
    │   └── Personal worlds...
    ├── Developer Cosmos
    │   ├── Agent Web Graph
    │   └── Other developer/project worlds...
    └── Company Cosmos
        └── Company worlds...
```

## Definitions

### Cosmos

**Cosmos** is the overall system/platform: the Semantic Operating Environment for Interchangeable Intelligence.

The product version belongs to the platform:

```text
Cosmos 1.5
```

Cosmos is not one individual project world, one model, one actor, or one view.

### Universe

The **Universe** is the aggregate conceptual scope of the worlds currently known or loaded by a Cosmos installation or view.

The Universe is not a separate durable world and does not create a second semantic authority. It is an aggregate over worlds.

Where Cosmos presents the loaded worlds together, the user-facing label for the Universe view is **All Worlds**.

### All Worlds

**All Worlds** is the presentation of the Universe.

It combines the currently loaded world graphs into one read-only visualization so their nodes, edges, and active bindings can be seen together.

All Worlds is therefore a view, not another world.

### World

A **World** is one durable Cosmos environment/instance with its own semantic graph, authority/provenance state, tasks, knowledge, artifacts, relationships, and runtime continuity.

Examples include:

- an individual personal environment;
- the Agent Web Graph developer/project environment;
- a company environment;
- Cosmos's own self-hosting environment.

A world can reference external systems of record without becoming authoritative for those external systems.

### Cosmos Prime

**Cosmos Prime** is the distinguished self-hosting world in which Cosmos represents, observes, and builds Cosmos itself.

Cosmos Prime is not the overall Cosmos platform and is not the parent container of Personal, Developer, or Company worlds. It is one special world inside the Universe.

"Prime" means primary/self-hosting reference world. It does not mean that other worlds derive their authority from Cosmos Prime.

### Personal Cosmos

**Personal Cosmos** is the family/environment kind for personal worlds.

A Cosmos installation may contain multiple Personal Cosmos worlds. The family name identifies the kind of world; it is not required to be one single global personal graph.

### Developer Cosmos

**Developer Cosmos** is the family/environment kind for software-development and project worlds.

A Cosmos installation may contain multiple Developer Cosmos worlds.

For example:

```text
Developer Cosmos
└── Agent Web Graph
    4 nodes · 2 edges · 1 active
```

The family label remains **Developer Cosmos**. The attached project/world name appears beneath or within that family rather than replacing the family name.

### Company Cosmos

**Company Cosmos** is the family/environment kind for organizational/company worlds.

A Cosmos installation may contain multiple Company Cosmos worlds.

## Presentation naming

The preferred top-level presentation order is:

```text
All Worlds | Cosmos Prime | Personal Cosmos | Developer Cosmos | Company Cosmos
```

When a specific world is selected inside a family, the presentation should preserve both levels of identity. For example:

```text
Developer Cosmos
Agent Web Graph
4 nodes · 2 edges · 1 active
```

This keeps the environment kind stable while making the active world explicit.

## Relationship between the terms

The terms answer different questions:

| Term | Meaning | Example |
|---|---|---|
| Cosmos | Overall system/platform | Cosmos 1.5 |
| Universe | Aggregate conceptual scope of loaded/known worlds | all loaded worlds together |
| All Worlds | Presentation of the Universe | combined view of the loaded worlds |
| Cosmos Prime | Self-hosting world | Cosmos repository projection |
| Personal Cosmos | Personal-world family/environment kind | a person's durable world |
| Developer Cosmos | Developer/project-world family/environment kind | Agent Web Graph |
| Company Cosmos | Company-world family/environment kind | an organization world |
| World | One durable environment/instance | Agent Web Graph |

## Architectural consequences

1. **Versioning belongs to Cosmos, not to an individual world.** A world may have its own revision/state, but `Cosmos 1.5` names the platform baseline.
2. **The Universe is an aggregate view, not a new ontology authority.** Combining worlds for observation does not merge their authority or provenance.
3. **Cosmos Prime is self-hosting, not hierarchical ownership.** It does not contain or govern other worlds merely because it is Prime.
4. **World families are stable classifications.** A project name must not replace the family name.
5. **Individual worlds remain independently identifiable.** Multiple Personal, Developer, and Company worlds can coexist.
6. **Context binding remains world/task scoped.** Showing several worlds together does not imply that all of their knowledge enters one Actor's ContextBundle.
7. **Cross-world relationships, if introduced, must preserve authority and provenance.** The Universe view itself does not create those relationships.

## Compatibility with Cosmos 1.5

This model is a terminology and presentation clarification discovered during Cosmos 1.5 empirical operation.

It does not change the frozen Cosmos 1.5 runtime contracts, ontology primitives, authorization model, context-binding semantics, or execution architecture.
