/**
 * Unit tests for Cosmos Modality Guard & BYOM Router (AC-021 & AC-024)
 */

import assert from 'node:assert';
import { readFileSync } from 'node:fs';
import { resolve, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = dirname(__filename);

import { ModalityGuard } from '../../tools/studio/modality_guard.js';
import { BYOMRouter } from '../../tools/studio/byom_router.js';

// Load catalog
const catalogPath = resolve(__dirname, '../../catalogs/model-modalities.json');
const catalog = JSON.parse(readFileSync(catalogPath, 'utf8'));

console.log('--- Testing ModalityGuard ---');
const guard = new ModalityGuard(catalog.profiles);

// 1. Test default model (DeepSeek V4 Pro)
assert.strictEqual(guard.activeModelId, 'deepseek-v4-pro');
assert.strictEqual(guard.canUploadMedia(), false, 'DeepSeek must not allow media uploads');
assert.strictEqual(guard.canStreamVoice(), false, 'DeepSeek must not allow voice streaming');

// 2. Test DeepSeek payload validation
const textPayload = { prompt: 'Hello world', images: [] };
const textResult = guard.validatePayload(textPayload);
assert.strictEqual(textResult.valid, true, 'Text payload must be valid for DeepSeek');

const imagePayload = { prompt: 'Analyze this image', images: ['data:image/png;base64,...'] };
const imageResult = guard.validatePayload(imagePayload);
assert.strictEqual(imageResult.valid, false, 'Image payload must be rejected client-side for DeepSeek');
assert(imageResult.error.includes('rejects modality: image'), 'Error message must specify rejected modality');
console.log('✓ DeepSeek text-only defense verified');

// 3. Test Switching to Multimodal Model (Claude 3.7 Sonnet)
guard.setActiveModel('claude-3-7-sonnet');
assert.strictEqual(guard.canUploadMedia(), true, 'Claude must allow media uploads');
assert.strictEqual(guard.canStreamVoice(), false, 'Claude does not have voice streaming');

const claudeImageResult = guard.validatePayload(imagePayload);
assert.strictEqual(claudeImageResult.valid, true, 'Image payload must be accepted for Claude 3.7 Sonnet');
console.log('✓ Claude vision affordance verified');

// 4. Test Switching to Voice Model (Gemini 2.5 Flash)
guard.setActiveModel('gemini-2-5-flash');
assert.strictEqual(guard.canUploadMedia(), true, 'Gemini must allow media');
assert.strictEqual(guard.canStreamVoice(), true, 'Gemini must allow voice');

const voicePayload = { prompt: 'Listen to this', audio: 'data:audio/mp3...' };
const voiceResult = guard.validatePayload(voicePayload);
assert.strictEqual(voiceResult.valid, true, 'Audio payload must be accepted for Gemini');
console.log('✓ Gemini voice streaming affordance verified');

// 5. Test Drop Interceptor
guard.setActiveModel('deepseek-v4-pro');
let dropBlocked = false;
let dropBlockedReason = '';
const fakeImageDropEvent = {
  preventDefault: () => {},
  dataTransfer: {
    files: [{ name: 'diagram.png', type: 'image/png' }]
  }
};
guard.interceptDrop(fakeImageDropEvent, (reason) => {
  dropBlocked = true;
  dropBlockedReason = reason;
});
assert.strictEqual(dropBlocked, true, 'Image drop must be intercepted for text-only DeepSeek');
assert(dropBlockedReason.includes('text-only'), 'Drop block reason must explain text-only limitation');
console.log('✓ Drag-and-drop client-side defense verified');

console.log('\n--- Testing BYOMRouter ---');
const router = new BYOMRouter(guard);

// Test router payload dispatch with text
const dispatchResult = await router.dispatch('Generate unit test');
assert.strictEqual(dispatchResult.model_id, 'deepseek-v4-pro');
assert.strictEqual(dispatchResult.provider, 'deepseek');
console.log('✓ BYOM text dispatch passed');

// Test router payload rejection with media when DeepSeek is active
let routerErrorThrown = false;
try {
  await router.dispatch('Check this layout', { images: ['img.png'] });
} catch (err) {
  routerErrorThrown = true;
  assert(err.message.includes('Modality Guard Rejection'), 'Error must originate from Modality Guard');
}
assert.strictEqual(routerErrorThrown, true, 'Router must abort dispatch without calling network when modalities mismatch');
console.log('✓ BYOM zero-network dispatch rejection verified');

console.log('\nAll Modality Guard & BYOM Router tests PASSED! (7/7)');
