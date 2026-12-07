/**
 * Unit tests for Cosmos Studio IP Sanitization Engine (AC-021 & AC-024)
 * Verifies that all 9 redaction rules prevent internal Cosmos IP leaks.
 */

import assert from 'node:assert';

function sanitizeCosmosInternals(text) {
  if (!text) return '';
  return text
    // R-01: Strip Cosmos IDs
    .replace(/cosmos:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/gi, '[node-ref]')
    // R-02: Strip system prompt references
    .replace(/(system prompt|system instruction|you are cosmos|your instructions)/gi, '[internal-context]')
    // R-03: Strip capability envelope references
    .replace(/(capability\.envelope|attempted\.effect|authorization\.decision|default\.deny)/gi, '[permission-check]')
    // R-04: Strip edge types
    .replace(/core\.(governed_by|depends_on|produces|consumes|binds_to|authorizes)/g, '[relationship]')
    // R-05: Strip graph traversal details
    .replace(/(reachability|binding\.record|context\.bundle|maintenance\.run)/gi, '[context-operation]')
    // R-06: Strip knowledge lifecycle states
    .replace(/(lifecycle\.transition|candidate|validated|stale|superseded)/gi, '[knowledge-state]')
    // R-07: Strip raw JSON graph fragments
    .replace(/\{[^}]*"node_type"\s*:\s*"[^"]+"\s*[^}]*\}/g, '[graph-data]')
    // R-08: Strip credentials
    .replace(/(api[_-]?key|bearer|sk-[a-zA-Z0-9]{20,}|AKIA[0-9A-Z]{16})[^\s"']*/gi, '[redacted-credential]')
    // R-09: Strip frozen core paths
    .replace(/(runtime\/cosmos_runtime|spec\/|schemas\/cosmos-record)/g, '[core-module]');
}

console.log('--- Testing 9-Rule IP Sanitization Pipeline ---');

// R-01: Cosmos ID redaction
const r01_in = 'Loaded entity from cosmos:01a05cd7-2a00-701c-8b14-7dea1b4907c7 successfully.';
const r01_out = sanitizeCosmosInternals(r01_in);
assert.strictEqual(r01_out, 'Loaded entity from [node-ref] successfully.');
console.log('[OK] R-01: Cosmos UUIDv7 successfully redacted');

// R-02: System prompt redaction
const r02_in = 'As stated in your system prompt, you are cosmos operating inside the environment.';
const r02_out = sanitizeCosmosInternals(r02_in);
assert.strictEqual(r02_out, 'As stated in your [internal-context], [internal-context] operating inside the environment.');
console.log('[OK] R-02: System prompt instructions redacted');

// R-03: Capability envelope redaction
const r03_in = 'Checking capability.envelope before attempted.effect. Decision: authorization.decision = default.deny';
const r03_out = sanitizeCosmosInternals(r03_in);
assert.strictEqual(r03_out, 'Checking [permission-check] before [permission-check]. Decision: [permission-check] = [permission-check]');
console.log('[OK] R-03: Capability envelope & effect gates redacted');

// R-04: Core edge types redaction
const r04_in = 'Traversed core.governed_by and core.depends_on edges.';
const r04_out = sanitizeCosmosInternals(r04_in);
assert.strictEqual(r04_out, 'Traversed [relationship] and [relationship] edges.');
console.log('[OK] R-04: Core edge types redacted');

// R-05: Graph traversal details redaction
const r05_in = 'Computed reachability for context.bundle using binding.record during maintenance.run.';
const r05_out = sanitizeCosmosInternals(r05_in);
assert.strictEqual(r05_out, 'Computed [context-operation] for [context-operation] using [context-operation] during [context-operation].');
console.log('[OK] R-05: Graph traversal mechanics redacted');

// R-06: Knowledge lifecycle states redaction
const r06_in = 'Promoted candidate to validated; marked old as superseded after lifecycle.transition.';
const r06_out = sanitizeCosmosInternals(r06_in);
assert.strictEqual(r06_out, 'Promoted [knowledge-state] to [knowledge-state]; marked old as [knowledge-state] after [knowledge-state].');
console.log('[OK] R-06: Lifecycle states redacted');

// R-07: Raw JSON graph record redaction
const r07_in = 'Discovered raw record: {"node_type": "entity", "name": "Secret"} in graph.';
const r07_out = sanitizeCosmosInternals(r07_in);
assert.strictEqual(r07_out, 'Discovered raw record: [graph-data] in graph.');
console.log('[OK] R-07: Raw JSON graph fragments redacted');

// R-08: Credential redaction
const r08_in = 'Using api_key=sk-12345678901234567890abcdef and AKIAIOSFODNN7EXAMPLE to authenticate.';
const r08_out = sanitizeCosmosInternals(r08_in);
assert.strictEqual(r08_out, 'Using [redacted-credential] and [redacted-credential] to authenticate.');
console.log('[OK] R-08: API credentials redacted');

// R-09: Frozen core paths redaction
const r09_in = 'Modified runtime/cosmos_runtime and read spec/ontology and schemas/cosmos-record.';
const r09_out = sanitizeCosmosInternals(r09_in);
assert.strictEqual(r09_out, 'Modified [core-module] and read [core-module]ontology and [core-module].');
console.log('[OK] R-09: Core implementation paths redacted');

console.log('All 9 IP Sanitization Rules PASSED! (9/9)');
