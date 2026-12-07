# Cosmos Identity, References, and Common Record Envelope

**Task:** P2.02  
**Status:** Normative Phase 2 ontology contract

## Stable Cosmos identity

Every Node and Edge has exactly one immutable Cosmos ID.

### ID format

The canonical logical form is:

~~~text
cosmos:<uuidv7>
~~~

Example:

~~~text
cosmos:0198f2d3-7b6a-7c41-8d22-6d7f6c5a1e91
~~~

Rules:

1. The UUID is version 7.
2. The `cosmos:` prefix is lowercase and fixed.
3. IDs are opaque. Consumers must not derive type, ownership, path, or meaning from the ID.
4. IDs are never reused.
5. A rename, move, subtype refinement, or storage migration does not change the ID.
6. Record type is stored separately; it is not encoded into the ID.

The ontology chooses UUIDv7 because stable identity must be globally collision-resistant and portable while avoiding mutable semantic names in keys.

## Internal references

An internal Cosmos reference is the stable ID of another Cosmos record.

Logical type:

~~~text
CosmosRef := "cosmos:<uuidv7>"
~~~

References must use IDs, never display names or filesystem paths alone.

A human-readable label may accompany a reference in a view, but the label is not part of reference identity.

## Names and aliases

### display_name

`display_name` is an optional human-readable current label.

It may change without changing identity.

### aliases

`aliases` is an optional set of historical or alternate human-readable names.

Aliases support search/orientation. They do not create alternate canonical identities.

### No name-as-key rule

The following are prohibited as sole identity:
- filename;
- folder path;
- repository path;
- model-generated title;
- person's display name;
- email address;
- external system display label.

They may be locators or attributes, but not the Cosmos identity.

## External locators

Cosmos can reference an object that remains authoritative outside Cosmos.

Logical `ExternalLocator`:

| Field | Required | Meaning |
|---|---:|---|
| `system` | yes | Namespaced external system type, e.g. `github`, `gdrive`, `crm.salesforce` |
| `uri` | yes | Stable or best-available locator |
| `external_id` | no | Provider-native stable object ID |
| `revision` | no | Commit/version/revision when source state matters |
| `display` | no | Human-readable locator label |

An ExternalLocator is **not** a CosmosRef.

Creating a Cosmos Node that contains an external locator does not transfer source authority to Cosmos.

## Reference categories

Phase 2 defines three reference categories:

### 1. CosmosRef

Points to a Cosmos Node or Edge by immutable Cosmos ID.

### 2. ExternalLocator

Points to an externally authoritative object.

### 3. ArtifactLocator

A specialized external/storage locator used by Artifact to identify where payload/content can be retrieved.

ArtifactLocator reuses the ExternalLocator shape and may later gain artifact-specific fields without changing Cosmos identity.

## Common record envelope

Every Node and Edge inherits this logical envelope:

| Field | Required | Type | Rule |
|---|---:|---|---|
| `id` | yes | CosmosRef-shaped ID | immutable unique Cosmos identity |
| `schema` | yes | string | schema identifier, e.g. `cosmos.node/1` |
| `record_type` | yes | enum | `node` or `edge` |
| `display_name` | no | string | human-readable, mutable |
| `aliases` | no | unique string array | search/orientation only |
| `authority` | yes | Authority block | exact shape defined P2.03 |
| `provenance` | yes | Provenance block/list | exact shape defined P2.03 |
| `temporal` | yes | Temporal block | exact shape defined P2.03 |
| `extensions` | no | object/map | namespaced extension data only |

Node adds `node_type`.

Edge adds `relation_type`, `source`, and `target`.

## Schema identifiers

Schema identifiers use:

~~~text
cosmos.<record-or-primitive>/<major>
~~~

Examples:

~~~text
cosmos.node/1
cosmos.edge/1
cosmos.actor/1
cosmos.knowledge/1
~~~

Rules:
- major schema number is explicit;
- compatible additive evolution may remain within the major line according to P2.08 rules;
- breaking semantic changes require a new major schema identifier;
- schema identity is separate from record identity.

## Extension namespace

`extensions` keys must be namespaced.

Recommended logical pattern:

~~~text
<namespace>.<key>
~~~

Example:

~~~yaml
extensions:
  finance.forecast_method: rolling_13_week
~~~

Core semantics must not depend on an unregistered extension field without an explicit ontology decision.

## Identity persistence rules

### Rename

Change `display_name`; preserve `id`.

### Move

Change storage/path locator; preserve `id`.

### External source relocation

Update locator metadata; preserve the Cosmos object's `id` if the semantic object is the same.

### Provider migration

Update ExternalLocator/system; preserve Cosmos identity if semantic continuity is established.

### Merge duplicate identities

Do not silently pick one and delete another.

Duplicate-resolution mechanics belong to later maintenance/lifecycle work. Structurally, one identity may later be marked as redirected/superseded by another through governed relationships.

### Split semantic object

A true semantic split creates new IDs because there are now distinct semantic objects. The original object's history remains traceable.

## Reference integrity rules established here

1. A CosmosRef must resolve to exactly one record within the addressed Cosmos environment/index.
2. IDs must be unique across Node and Edge records.
3. An Edge source/target must resolve to Node records, not Edge records.
4. Display names and aliases may collide; IDs may not.
5. External locators may collide only when multiple Cosmos records intentionally refer to the same external object; such cases require explicit semantic justification and later integrity checks.
6. Deleting/moving a storage file must not implicitly delete the Cosmos identity.

## Portability rule

Canonical Cosmos semantic identity cannot depend on:
- one repository;
- one filesystem root;
- one database primary key;
- one model provider;
- one cloud account.

Storage adapters may maintain local indexes from Cosmos ID to physical representation.

## Deferred

P2.03 defines exact `authority`, `provenance`, and `temporal` block fields.

P2.08 defines canonical serialization and machine schemas.

## Verification

### Gate 1 — Rename/move stability

**PASS.** ID is opaque and immutable; names and locators are separate mutable fields.

### Gate 2 — References do not depend on display names

**PASS.** Internal references use Cosmos IDs only.

### Gate 3 — External authority remains external

**PASS.** ExternalLocator is separate from Cosmos identity and does not imply authority transfer.

## Conclusion

Identity and reference semantics are fixed.

Next: **P2.03 — Define provenance, authority, and temporal metadata**.
