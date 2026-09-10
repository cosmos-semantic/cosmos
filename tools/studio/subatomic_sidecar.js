/**
 * Cosmos Subatomic Progress Sidecar (AC-021 & Subatomic Protocol)
 * Renders real-time PR-level units, live checkmarks, and verification gates.
 */

export class SubatomicSidecar {
  constructor(containerElement, initialTasks = []) {
    this.container = containerElement;
    this.tasks = initialTasks;
    this.render();
  }

  setTasks(tasks) {
    this.tasks = tasks;
    this.render();
  }

  updateTaskStatus(taskId, completed, evidence = null) {
    const task = this.tasks.find(t => t.id === taskId);
    if (task) {
      task.completed = completed;
      if (evidence) task.evidence = evidence;
      this.render();
    }
  }

  render() {
    if (!this.container) return;
    const total = this.tasks.length;
    const done = this.tasks.filter(t => t.completed).length;
    const pct = total > 0 ? Math.round((done / total) * 100) : 0;

    this.container.innerHTML = `
      <div class="subatomic-panel-header">
        <div class="subatomic-title">
          <span class="subatomic-pill-indicator"></span>
          <span>PLANNER</span>
        </div>
        <span class="subatomic-progress-pct">${done}/${total} (${pct}%)</span>
      </div>
      <div class="subatomic-progress-bar">
        <div class="progress-fill" style="width: ${pct}%"></div>
      </div>
      <ul class="subatomic-task-list">
        ${this.tasks.map(t => `
          <li class="subatomic-task-item ${t.completed ? 'done' : 'pending'}">
            <span class="check-icon">${t.completed ? '✓' : '○'}</span>
            <div class="task-desc">
              <span class="task-name">${t.name}</span>
              ${t.evidence ? `<small class="task-evidence">${t.evidence}</small>` : ''}
            </div>
          </li>
        `).join('')}
      </ul>
    `;
  }
}
