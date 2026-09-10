// Cosmos Studio Vibe Mode Runtime
// Discovers live DSH URL and handles seamless navigation.

document.addEventListener('DOMContentLoaded', () => {
  const dshFrame = document.getElementById('dshFrame');

  async function syncDshUrl() {
    try {
      const res = await fetch('/api/cosmos/info');
      const data = await res.json();
      if (data.dsh_url && dshFrame) {
        if (!dshFrame.src || dshFrame.src === 'about:blank' || dshFrame.src !== data.dsh_url) {
          dshFrame.src = data.dsh_url;
        }
      }
    } catch (e) {
      console.warn('Vibe sync warning:', e);
    }
  }



  syncDshUrl();
  console.log('Cosmos Studio Vibe Mode active (Claude/ChatGPT Web replica).');

  // P6.02: Model/Harness Swap — World identity is always preserved.
  async function swapModel(model, harness) {
    const res = await fetch('/api/cosmos/swap', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ model, harness })
    });
    const data = await res.json();
    if (!data.world_identity_preserved) {
      console.error('CRITICAL: World identity changed during swap!', data);
    }
    return data;
  }

  // P6.03: Fetch the model/harness selection experience.
  // Returns every available model with status, capabilities, privacy,
  // cost, latency, constraints, route, and credentials_configured.
  async function fetchSelection() {
    const res = await fetch('/api/cosmos/selection');
    return res.json();
  }

  // Expose for overlay modules
  window.CosmosStudio = { swapModel, syncDshUrl, fetchSelection };
});
