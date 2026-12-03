document.addEventListener('DOMContentLoaded', () => {
  const terminalPanel = document.getElementById('ideTerminalPanel');
  const toggleBtn = document.getElementById('ideToggleTerminalBtn');
  const collapseBtn = document.getElementById('ideCollapseTermBtn');
  const termInput = document.getElementById('ideTerminalInput');
  const runBtn = document.getElementById('ideRunBtn');
  const termOutput = document.getElementById('ideTermOutput');

  function toggleTerminal() {
    terminalPanel.classList.toggle('collapsed');
    toggleBtn.classList.toggle('active', !terminalPanel.classList.contains('collapsed'));
    if (!terminalPanel.classList.contains('collapsed')) {
      setTimeout(() => termInput.focus(), 100);
    }
  }

  if (toggleBtn) toggleBtn.addEventListener('click', toggleTerminal);
  if (collapseBtn) collapseBtn.addEventListener('click', toggleTerminal);

  async function runCommand(cmd) {
    if (!cmd.trim()) return;
    const pLine = document.createElement('div');
    pLine.className = 'feed-line prompt-line';
    pLine.textContent = `PS C:\\path\\to\\your\\project> ${cmd}`;
    termOutput.appendChild(pLine);
    termOutput.scrollTop = termOutput.scrollHeight;

    try {
      const res = await fetch('/api/terminal/exec', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ command: cmd })
      });
      const data = await res.json();
      const outLine = document.createElement('div');
      outLine.className = `feed-line output-line ${data.exit_code === 0 ? 'success' : 'error'}`;
      outLine.textContent = data.output || '(no output)';
      termOutput.appendChild(outLine);
    } catch (e) {
      const errLine = document.createElement('div');
      errLine.className = 'feed-line output-line error';
      errLine.textContent = `Error: ${e.message}`;
      termOutput.appendChild(errLine);
    }
    termOutput.scrollTop = termOutput.scrollHeight;
  }

  if (runBtn && termInput) {
    runBtn.addEventListener('click', () => {
      const cmd = termInput.value;
      termInput.value = '';
      runCommand(cmd);
    });
    termInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        const cmd = termInput.value;
        termInput.value = '';
        runCommand(cmd);
      }
    });
  }
});
