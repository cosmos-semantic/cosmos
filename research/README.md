# Cosmos Research Provenance

**Task:** P1.08 — Establish the research provenance surface  
**Status:** Phase 1 research contract

## Purpose

The `research/` surface stores external evidence and analysis that may inform Cosmos without allowing external ideas, model interpretations, or speculative conclusions to become indistinguishable from approved Cosmos architecture.

The central rule is:

> **Research informs architecture. Research is not architecture unless an explicit Cosmos decision adopts it.**

## Four classes that must remain separate

Every research record must distinguish these classes.

### 1. External claim

What the external source actually says or demonstrates.

This should be paraphrased accurately, with a short quotation only when necessary and permitted.

An external claim belongs to the source, not Cosmos.

### 2. Cosmos interpretation

What Cosmos researchers/builders infer from the external claim.

An interpretation may be useful or incorrect. It must not be presented as if the source itself made the interpretation.

### 3. Cosmos decision

A design choice that Cosmos has explicitly adopted through the project governance process.

A research file must not create a Cosmos decision merely by labeling an idea compelling.

If research led to an approved decision, link to the canonical decision/specification/issue/PR where the decision became authoritative.

### 4. Unresolved hypothesis

A proposition worth testing or considering that has not been accepted as Cosmos architecture.

Hypotheses should remain visibly unresolved until evidence and approval move them elsewhere.

## Source record template

A research record should use a clear human-readable structure similar to:

~~~markdown
# [Source / topic]

## Source identity

- Source type:
- Title:
- Author / organization:
- Published/version date:
- Accessed date:
- Stable locator:
- Version / commit / revision:
- Local evidence artifact, if any:

## External claims

### Claim R-01
Paraphrase the source claim.

Evidence locator:
Exact page/section/timestamp/path/line/commit when available.

## Cosmos interpretation

### Interpretation I-01
What Cosmos infers from R-01.

Status: interpretation, not decision.

## Cosmos decisions

None.

OR:

### Decision link
Adopted in: [canonical decision/spec/issue/PR]
What was adopted:
What was not adopted:

## Unresolved hypotheses

### Hypothesis H-01
Statement:
What would support it:
What would falsify or weaken it:

## Limitations

- source limitations;
- uncertainty;
- missing evidence;
- version/staleness risks.
~~~

This template is guidance, not a Phase 2 semantic schema.

## Minimum provenance expectations

### Public web source

Record:
- title;
- author/publisher when known;
- stable URL/locator;
- publication/version date when known;
- access date;
- specific section/page/timestamp for material claims when possible.

### Paper

Prefer:
- paper title;
- authors;
- stable identifier such as DOI/arXiv identifier;
- version/date;
- page/section for claim-level evidence.

### Git repository

Prefer:
- repository identity;
- file/path;
- commit SHA or release/tag when the claim depends on code/document state;
- line/section locator when practical.

A link to a moving `main` branch alone is weaker provenance than a pinned commit.

### Video/audio/course material

Prefer:
- creator;
- title/lesson;
- publication/version date when known;
- stable locator;
- timestamp;
- transcript or notes locator when lawfully available.

Do not represent remembered wording as a verbatim quotation.

### Community discussion

Record:
- platform/community;
- author/handle when relevant;
- date;
- stable locator;
- whether the material is anecdote, implementation report, opinion, or measured result.

Community evidence may generate hypotheses. It is not automatically generalizable evidence.

### Internal experiment

Record:
- experiment objective;
- environment/version;
- method;
- inputs;
- observable result;
- limitations;
- artifact/test reference.

## Evidence strength is not authority

A highly credible external source can still be only **external evidence**.

An approved Cosmos decision can be authoritative for the project even when it was informed by uncertain evidence, provided the uncertainty is recorded.

These are different axes:

- **Evidence quality:** how strongly is a claim supported?
- **Project authority:** has Cosmos adopted a rule/design?

Do not collapse them.

## Citation rules

1. Cite the source that supports the external claim.
2. Place provenance close enough to the claim that the relationship is unambiguous.
3. Prefer stable/versioned locators.
4. Distinguish direct observation, paraphrase, quotation, inference, and decision.
5. Never invent a citation or source location.
6. If a source cannot be re-located, mark the evidence as incomplete rather than presenting memory as proof.
7. When an external source changes over time, preserve the version/revision used for the Cosmos conclusion when possible.

## From research to canonical Cosmos design

Research enters the architecture only through an explicit governed path:

~~~text
External source
      ↓
External claim + provenance
      ↓
Cosmos interpretation / hypothesis
      ↓
Evaluation
      ↓
Explicit approved decision
      ↓
Canonical Cosmos doc/spec
~~~

The research record should then link to the canonical result.

The canonical architecture should not depend on readers reconstructing the decision from research notes.

## From canonical design back to evidence

Where an architectural claim materially depends on research, the canonical design or associated decision record should be able to point back to the supporting research record.

This creates bidirectional **traceability of reasoning** without making the research file a second architectural authority.

## Staleness and source change

Research evidence can become stale even when a Cosmos decision remains active.

A research record should therefore preserve:
- source version/date where possible;
- known update risk;
- later contradictory evidence;
- whether the adopted Cosmos decision should be re-evaluated.

Automated staleness mechanics belong to Phase 5.

## What belongs in research/

Appropriate:
- papers and source analyses;
- external architecture studies;
- model/vendor engineering research;
- community implementation observations;
- benchmark notes;
- comparative technical research;
- experiment reports;
- unresolved hypotheses.

Not appropriate as the only home for:
- approved Cosmos architecture;
- project status;
- active task state;
- canonical primitive definitions;
- binding capability policy;
- secrets/credentials.

## Naming guidance

Use descriptive, source-oriented filenames rather than vague labels.

Examples:

~~~text
research/
  anthropic-context-engineering.md
  icm-paper.md
  filesystem-agent-state.md
  graph-context-reachability-experiment.md
~~~

This is organizational guidance, not a required final storage ontology.

## P1.08 verification

### Gate 1 — External claim versus Cosmos design

**PASS.** The four-class model explicitly separates external claims, Cosmos interpretations, Cosmos decisions, and unresolved hypotheses.

### Gate 2 — Evidence traceability

**PASS.** Minimum provenance requirements and the source-record template provide a path from a Cosmos conclusion to source evidence when evidence exists.

### Gate 3 — Research is not automatic authority

**PASS.** Only an explicit governed adoption path can move a research conclusion into canonical Cosmos architecture.

## Conclusion

The research provenance surface is defined.

The next approved task is **P1.09 — Run the Phase 1 cold-start architecture walk test**.
