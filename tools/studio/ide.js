document.addEventListener('DOMContentLoaded', async () => {
  const terminalPanel = document.getElementById('ideTerminalPanel');
  const toggleBtn = document.getElementById('ideToggleTerminalBtn');
  const collapseBtn = document.getElementById('ideCollapseTermBtn');
  const termInput = document.getElementById('ideTerminalInput');
  const runBtn = document.getElementById('ideRunBtn');
  const termOutput = document.getElementById('ideTermOutput');

  const envTag = document.getElementById('ideEnvTag');
  const envLine = document.getElementById('ideEnvLine');
  const promptLine = document.getElementById('idePromptLine');
  const prompt = document.getElementById('idePrompt');
  const worldEl = document.getElementById('ideWorld');
  const codeTextarea = document.getElementById('ideCodeTextarea');

  let projectRoot = "C:\\path\\to\\your\\project";
  let environment = "loading…";
  let worldHash = "loading…";
  let liveNodes = 0;
  let edges = 0;
  let invariants = "loading…";

  async function loadIdentity() {
    try {
      const info = await fetchJson("/api/cosmos/info");
      environment = info.environment || "loading…";
      liveNodes = info.live_nodes ?? 0;
      edges = info.edges ?? 0;
      invariants = info.invariants_verified ? "100% verified" : "unverified";
      if (envTag) envTag.textContent = environment;
      if (envLine) envLine.textContent = `Environment: ${environment}`;
      if (codeTextarea) {
        codeTextarea.value = `// Cosmos Studio IDE Workbench\n// Focused developer workspace for code editing & terminal execution.\n\nexport const environment = {\n  world: ${JSON.stringify(environment)},\n  nodes: ${liveNodes},\n  edges: ${edges},\n  invariants: "${invariants}"\n};\n\nconsole.log("Cosmos Studio IDE Workbench ready.");`;
      }
    } catch (e) {
      // keep defaults
    }
    try {
      const identity = await fetchJson("/api/cosmos/world-identity");
      projectRoot = identity.project_root || "C:\\path\\to\\your\\project";
      worldHash = identity.world_hash ? identity.world_hash.slice(0, 12) : "loading…";
      if (promptLine) promptLine.textContent = `PS ${escapePath(projectRoot)} >`;
      if (prompt) prompt.textContent = `PS ${escapePath(projectRoot)} >`;
      if (worldEl) worldEl.textContent = `${worldHash} (${liveNodes} nodes / ${edges} edges)`;
    } catch (e) {
      // keep defaults
    }
  }

  async function fetchJson(path) {
    const res = await fetch(path, { credentials: "same-origin" });
    if (!res.ok) throw new Error(`${path} ${res.status}`);
    return res.json();
  }

  function escapePath(p) {
    return String(p).replace(/\\/g, "\\\\");
  }

  await loadIdentity();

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
    pLine.textContent = `PS ${escapePath(projectRoot)}> ${cmd}`;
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
