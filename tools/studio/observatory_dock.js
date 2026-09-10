/**
 * Cosmos Observatory Embedded Dock (AC-021)
 * Integrates the 3D celestial Observatory into the workbench as a collapsible dock
 * or expands it full-screen for architectural reviews.
 */

export class ObservatoryDock {
  constructor(containerElement, observatoryUrl = 'http://127.0.0.1:8765/') {
    this.container = containerElement;
    this.observatoryUrl = observatoryUrl;
    this.isExpanded = false;
    this.isDocked = true;
    this.iframe = null;
    this.render();
  }

  render() {
    if (!this.container) return;
    this.container.innerHTML = `
      <div class="observatory-dock-chrome">
        <div class="dock-title">
          <span class="dock-dot"></span>
          <span>Cosmos 3D Observatory</span>
        </div>
        <div class="dock-actions">
          <button id="dockExpandBtn" class="dock-btn" title="Expand Full-Screen">⤢</button>
          <button id="dockExternalBtn" class="dock-btn" title="Open in Browser">↗</button>
        </div>
      </div>
      <div class="dock-viewport">
        <iframe id="observatoryIframe" src="${this.observatoryUrl}" title="Cosmos 1.5 Semantic Graph" sandbox="allow-scripts allow-same-origin"></iframe>
      </div>
    `;

    this.iframe = this.container.querySelector('#observatoryIframe');
    const expandBtn = this.container.querySelector('#dockExpandBtn');
    const externalBtn = this.container.querySelector('#dockExternalBtn');

    if (expandBtn) {
      expandBtn.addEventListener('click', () => this.toggleExpand());
    }
    if (externalBtn) {
      externalBtn.addEventListener('click', () => {
        window.open(this.observatoryUrl, '_blank');
      });
    }
  }

  toggleExpand() {
    this.isExpanded = !this.isExpanded;
    if (this.container) {
      this.container.classList.toggle('expanded', this.isExpanded);
    }
    const expandBtn = this.container.querySelector('#dockExpandBtn');
    if (expandBtn) {
      expandBtn.textContent = this.isExpanded ? '⤡' : '⤢';
      expandBtn.title = this.isExpanded ? 'Restore Dock' : 'Expand Full-Screen';
    }
  }
}
