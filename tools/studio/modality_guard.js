/**
 * Cosmos Modality Guard (AC-024)
 * Client-side defensive input triage to prevent 400 API context corruptions.
 */

export class ModalityGuard {
  constructor(profiles = {}) {
    this.profiles = profiles;
    this.activeModelId = 'deepseek-v4-pro';
    this.activeProfile = this.profiles[this.activeModelId] || {
      model_id: 'deepseek-v4-pro',
      display_name: 'DeepSeek V4 Pro (Text-Only)',
      modalities: ['text'],
      supports_media_upload: false,
      supports_voice_streaming: false
    };
  }

  setProfiles(profiles) {
    this.profiles = profiles;
    this.activeProfile = this.profiles[this.activeModelId] || this.activeProfile;
  }

  setActiveModel(modelId) {
    if (this.profiles[modelId]) {
      this.activeModelId = modelId;
      this.activeProfile = this.profiles[modelId];
      return this.activeProfile;
    }
    console.warn(`[ModalityGuard] Unknown modelId: ${modelId}. Defaulting to text-only.`);
    this.activeModelId = modelId;
    this.activeProfile = {
      model_id: modelId,
      display_name: modelId,
      modalities: ['text'],
      supports_media_upload: false,
      supports_voice_streaming: false
    };
    return this.activeProfile;
  }

  canUploadMedia() {
    return !!this.activeProfile.supports_media_upload;
  }

  canStreamVoice() {
    return !!this.activeProfile.supports_voice_streaming;
  }

  hasModality(modality) {
    return (this.activeProfile.modalities || []).includes(modality);
  }

  interceptAttachmentClick(event, onBlocked, onAllowed) {
    if (!this.canUploadMedia()) {
      if (event && event.preventDefault) event.preventDefault();
      const reason = `Model '${this.activeProfile.display_name}' is text-only. Media attachments are disabled to prevent API context errors.`;
      if (typeof onBlocked === 'function') onBlocked(reason);
      return false;
    }
    if (typeof onAllowed === 'function') onAllowed();
    return true;
  }

  interceptDrop(event, onBlocked, onAllowed) {
    if (event && event.preventDefault) event.preventDefault();
    const files = event?.dataTransfer?.files || [];
    if (files.length === 0) return true;

    const hasMedia = Array.from(files).some(f =>
      f.type.startsWith('image/') || f.type.startsWith('audio/') || f.type.startsWith('video/')
    );

    if (hasMedia && !this.canUploadMedia()) {
      const reason = `Blocked media drop: '${this.activeProfile.display_name}' is text-only. Context window protected from API rejection.`;
      if (typeof onBlocked === 'function') onBlocked(reason, files);
      return false;
    }

    if (typeof onAllowed === 'function') onAllowed(files);
    return true;
  }

  validatePayload(payload) {
    const requestedModalities = ['text'];
    if (payload.images && payload.images.length > 0) requestedModalities.push('image');
    if (payload.audio) requestedModalities.push('audio');
    if (payload.video) requestedModalities.push('video');

    const supported = this.activeProfile.modalities || ['text'];
    const unsupported = requestedModalities.filter(m => !supported.includes(m));

    if (unsupported.length > 0) {
      return {
        valid: false,
        error: `Model '${this.activeProfile.display_name}' rejects modality: ${unsupported.join(', ')}. Context window protected.`
      };
    }
    return { valid: true };
  }
}
