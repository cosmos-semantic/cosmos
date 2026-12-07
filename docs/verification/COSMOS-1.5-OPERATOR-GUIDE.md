# Cosmos 1.5 Operator Guide Verification

**Task:** V1.5.03 — Publish the practical Cosmos 1.5 operator guide  
**Guide:** `docs/OPERATOR-GUIDE.md`  
**Operator helper:** `tools/cosmos15_operator.py`  
**Tests:** `runtime/tests/test_cosmos15_operator.py`

## Verified operator path

The V1.5 operator surface provides four concrete operations without modifying the frozen core:

1. `bootstrap` — attach an existing Git repository as a Developer Cosmos environment pack.
2. `validate` — validate the generated pack and graph with the existing Phase 8/ontology validators.
3. `prove` — execute its cases through the existing temporary-workspace ProofHarness.
4. `live-read` — run an actual project-root repository read through the frozen Phase 7 runtime into a persistent SQLite database.

## Bootstrap safety

Bootstrap writes only:

- `cosmos.environment.json`
- `.cosmos/graph.json`
- `.cosmos/first-inspection.json`
- `.cosmos/actor-scripts.json`
- `.cosmos/learning.json`

It refuses to overwrite existing Cosmos onboarding files unless `--force` is explicitly supplied.

It does not commit files.

The initial resource permits only `repository.read` and constrains the first case to one existing tracked file.

## Proof versus live operation

`prove` copies the declared repository resource into a temporary workspace before executing. Source project code cannot be changed by that case.

`live-read` intentionally uses the actual project root so the durable runtime/Binding/Event state is real.

It hard-rejects:

- any expected effect other than allow-listed `repository.read`;
- multiple repository resources;
- a repository resource that advertises non-read actions.

## Observatory integration

The live-read database is persistent and can be passed directly to:

```bash
python -m tools.reference_observatory --runtime-db <db>
```

This allows the first project run to visibly light the selected ContextBundle nodes.

## Honest boundary

The operator helper is onboarding/reference tooling.

It does not create a new production runtime or a parallel Cosmos architecture.

Real provider/model deployment still composes the frozen model-adapter, binder, authorization, adapter, execution, evidence and learning contracts.

## Gate

- bootstrap produces a valid pack from a real temporary Git project;
- generated pack passes ontology/pack validation;
- safe proof passes with mandatory recall = 1.0 and unauthorized effects = 0;
- live-read uses the real project root but cannot mutate it;
- persistent SQLite activation is readable by Observatory;
- overwrite protection works;
- frozen-core verification remains green;
- complete runtime regression remains green.
