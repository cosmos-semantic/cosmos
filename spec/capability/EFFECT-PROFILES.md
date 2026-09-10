# Cosmos Capability Effect Profiles

**Task:** P6.06  
**Status:** Normative Phase 6 authority contract

## Purpose

Generic Capability semantics become enforceable only when concrete effect classes define:

- actions;
- resource scope;
- constraints;
- evidence expectations;
- adapter responsibilities.

Tool availability is never equivalent to authority.

## Common profile rule

Every effect profile defines:

~~~text
EffectProfile
- action namespace
- resource kind
- allowed scope dimensions
- parameter constraints
- evidence obligations
- normalization rules
- high-impact classification hooks
~~~

## Filesystem profile

### Actions

- `filesystem.read`
- `filesystem.write`
- `filesystem.create`
- `filesystem.delete`
- `filesystem.execute`

### Resource scope

May constrain:

- root directory;
- exact file;
- path pattern;
- file type;
- symlink policy;
- maximum bytes/files.

### Core rules

- read does not imply write;
- write does not imply delete;
- execute does not imply write;
- path traversal outside allowed root is denied;
- ambiguous symlink resolution fails closed.

## Repository profile

### Actions

- `repository.read`
- `repository.write`
- `repository.branch.create`
- `repository.pull_request.create`
- `repository.pull_request.update`
- `repository.merge`
- `repository.admin`

### Resource scope

May constrain:

- repository;
- branch/ref;
- file/path;
- PR;
- organization/project.

### Core rules

- repository.write does not imply merge;
- merge does not imply admin;
- Repo A authority never silently extends to Repo B;
- branch/path constraints must be enforced after ref normalization;
- force-push/admin are separate higher-impact effects.

## Network profile

### Action

- `network.request`

### Resource scope

May constrain:

- scheme;
- hostname/domain;
- port;
- path/endpoint;
- HTTP method/protocol;
- destination IP class where applicable;
- request size/rate class.

### Core rules

- network access may be granted independently of filesystem/repository access;
- domain allow does not imply unrestricted subdomain unless profile says so;
- method constraints are explicit;
- unknown redirect destination must be reauthorized or blocked;
- network authority does not grant credential authority.

## Credential profile

### Actions

- `credential.reference`
- `credential.use`

### Resource scope

Credential resources are secure references/handles, never raw secret material in ordinary semantic Knowledge.

### Core rules

Possessing or seeing a credential reference does not authorize use.

Credential use requires:

1. applicable `credential.use` authority;
2. authority for the target effect itself;
3. compatible credential scope;
4. secure runtime access through a secret-handling boundary.

A credential cannot enlarge action/resource scope.

## Tool profile

### Action

- `tool.invoke`

### Resource scope

May constrain:

- tool ID;
- tool operation;
- argument profile;
- target resources reachable through the tool.

### Core rule

A tool is an adapter, not an authority source.

If tool invocation can cause a repository/network/filesystem/external effect, authorization must also satisfy the underlying effect authority or the tool's effect profile must encode equivalent bounded scope.

## External-system profile

### Actions

- `external.read`
- `external.create`
- `external.write`
- `external.delete`
- domain-specific namespaced actions.

### Resource scope

May constrain:

- system/account;
- object type;
- object ID;
- tenant;
- operation;
- field set.

### Core rules

- external read does not imply external write;
- source-of-truth authority remains external where applicable;
- write authority does not transfer canonical ownership into Cosmos;
- destructive external effects may require P6.07 high-impact controls.

## Example: repository capability

~~~text
action: repository.write
resources:
  - github:Mbuso-Harvey/Cosmos
constraints:
  branches: [feature/*]
  paths: [spec/**, docs/**]
~~~

This authorizes only matching writes.

It does not authorize:
- merge;
- delete repository;
- write another repository;
- network calls unrelated to the repository adapter.

## Example: network capability

~~~text
action: network.request
resources:
  - https://api.example.com
constraints:
  methods: [GET]
  paths: [/v1/status, /v1/items/*]
~~~

A POST or request to another host is out of scope.

## Example: credential + network

To call a protected API, runtime needs both:

- `network.request` for the target endpoint;
- `credential.use` for the appropriate credential reference.

Neither grant substitutes for the other.

## Adapter boundary

Adapters are responsible for:

- normalizing concrete tool/provider requests into AttemptedEffect;
- exposing performed-effect evidence;
- not bypassing the authorization decision.

Adapters do not decide policy.

## Secret material boundary

Raw secrets remain outside ordinary Cosmos semantic state.

Cosmos may durably store:

- credential reference ID;
- provider/system;
- scope metadata;
- owner;
- validity;
- Capability relationships;
- evidence/audit references.

Secret bytes/tokens/keys belong to secure external storage/runtime.

## Profile extensibility

New effect profiles may be added through namespaced actions.

They must define:

- matching semantics;
- resource normalization;
- constraints;
- evidence;
- high-impact classification.

Unknown profile semantics fail closed.

## Verification

**PASS:** filesystem/repository/network/tool effects are independently scoped.

**PASS:** tool availability cannot create underlying resource authority.

**PASS:** credential possession/reference does not grant use.

**PASS:** credential use requires both credential and target-effect authority.

**PASS:** raw secrets remain outside ordinary Cosmos semantic state.

Next: **P6.07 — Define destructive/high-impact actions and evidence obligations**.
