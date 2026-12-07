# Actor Primitive

**Task:** P2.04  
**Schema identity:** `cosmos.actor/1`  
**Base:** Node

## Meaning

Actor represents an entity in its capacity to perform, request, approve, observe, or participate in actions.

## Required fields

Common Node envelope plus:

| Field | Type |
|---|---|
| `node_type` | literal `actor` |
| `actor_type` | enum: `human`, `model`, `service`, `system` |

## Optional fields

- `provider`: external/provider namespace when relevant.
- `implementation`: model/service/system implementation label, not identity.
- `external_locator`: ExternalLocator for an externally authoritative actor account/service identity.
- `roles`: unique array of namespaced role labels used for orientation/policy input, not canonical identity.
- `description`: human-readable description.

## Model actors

A model Actor may describe a model execution identity/class without binding Cosmos to the model.

Example logical values:

~~~yaml
node_type: actor
actor_type: model
provider: anthropic
implementation: claude-example
~~~

The Cosmos ID remains independent of provider-specific session IDs.

## Human actors

Human Actors use Cosmos IDs. Personally identifying account data should remain in appropriate external identity systems or protected attributes rather than becoming required ontology fields.

## Service/system actors

A deterministic service or technical system is an Actor when represented as capable of performing actions.

## Constraints

1. Actor identity cannot depend solely on provider session ID or display name.
2. Roles do not grant capability by themselves.
3. A model Actor is provenance for work it performed but is not automatically factual authority.
4. Capability is represented separately and related to Actor through Edge/Task context.
5. Secret credentials are never Actor fields.

## Verification

**PASS:** Human, model, service, and system actors share one vendor-neutral semantic representation.
