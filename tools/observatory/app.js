const canvas = document.getElementById('sky');
const ctx = canvas.getContext('2d');
const nodeCount = document.getElementById('nodeCount');
const edgeCount = document.getElementById('edgeCount');
const activeCount = document.getElementById('activeCount');
const liveDot = document.getElementById('liveDot');
const statusText = document.getElementById('statusText');
const details = document.getElementById('details');
const trace = document.getElementById('trace');
const traceSummary = document.getElementById('traceSummary');
const traceEvents = document.getElementById('traceEvents');
const traceChevron = document.getElementById('traceChevron');
const worldEyebrow = document.getElementById('worldEyebrow');
const projectSubnav = document.getElementById('projectSubnav');
const projectPills = document.getElementById('projectPills');
const hud = document.querySelector('.hud');

const WORLD_TITLES = {
  all: 'UNIVERSE',
  self_hosting: 'PRIME',
  personal: 'PERSONAL',
  developer: 'DEVELOPER',
  company: 'COMPANY',
};

let graph = {nodes: [], edges: []};
let nodeMap = new Map();
let activeRefs = new Set();
let activeRoles = {};
let projected = [];
let angleY = 0.15, angleX = -0.12;
let zoom = 1;
let autoRotate = true;
let dragging = false, lastX = 0, lastY = 0;
let lastBindingId = null;
let traceTimer = null;

let currentWorld = 'all';
let currentProject = 'all';
let availableProjects = [];
let activeProjectId = null;
let activeLiveProjectIds = new Set();

const colors = {
  actor: '#c395ff', knowledge: '#67e7ff', task: '#ffd572',
  artifact: '#9dbdff', entity: '#f4f7ff', event: '#ff9d72',
  capability: '#82ffad', context_bundle: '#ff91ef', session: '#c8a5ff',
  node: '#d7e4ff'
};

function updateTraceCeiling() {
  if (!hud) return;
  const hudRect = hud.getBoundingClientRect();
  const hudBottom = hudRect.bottom;
  const clearanceTop = hudBottom + 16;
  const availableHeight = Math.max(120, window.innerHeight - 54 - clearanceTop);
  const maxTrayHeight = Math.min(340, availableHeight);
  document.documentElement.style.setProperty('--trace-max-height', `${maxTrayHeight}px`);
  document.documentElement.style.setProperty('--trace-body-max-height', `${Math.max(80, maxTrayHeight - 44)}px`);
}

function resize() {
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  canvas.width = innerWidth * dpr; canvas.height = innerHeight * dpr;
  canvas.style.width = innerWidth + 'px'; canvas.style.height = innerHeight + 'px';
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  updateTraceCeiling();
}
addEventListener('resize', resize); resize();

async function loadProjects() {
  try {
    const res = await fetch('/api/projects', {cache: 'no-store'});
    const data = await res.json();
    availableProjects = data.projects || [];
    renderProjectPills();
  } catch (e) {
    console.error('Failed to load projects:', e);
  }
}

function renderProjectPills() {
  if (!projectPills) return;
  projectPills.innerHTML = '';

  const allBtn = document.createElement('button');
  allBtn.className = 'project-pill' + (currentProject === 'all' ? ' active' : '');
  const totalNodes = availableProjects.reduce((s, p) => s + (p.node_count || 0), 0);
  const totalEdges = availableProjects.reduce((s, p) => s + (p.edge_count || 0), 0);
  const anyLive = availableProjects.some(p =>
    p.is_live || activeLiveProjectIds.has(p.id) || activeProjectId === p.id
  );
  const badgeStr = totalNodes > 0 ? `(${totalNodes}n · ${totalEdges}e)` : '';
  allBtn.innerHTML = `
    <span class="pill-dot${anyLive ? ' live' : ''}"></span>
    <span>All Projects</span>
    ${badgeStr ? `<span class="pill-badge">${badgeStr}</span>` : ''}
  `;
  allBtn.onclick = () => selectProject('all');
  projectPills.appendChild(allBtn);


  availableProjects.forEach(proj => {
    const btn = document.createElement('button');
    const isProjActive = currentProject === proj.id;
    const isLive = Boolean(
      proj.is_live ||
      activeProjectId === proj.id ||
      activeLiveProjectIds.has(proj.id) ||
      (activeRefs.size > 0 && proj.id === 'cosmos')
    );
    btn.className = 'project-pill' + (isProjActive ? ' active' : '');
    btn.innerHTML = `
      <span class="pill-dot${isLive ? ' live' : ''}"></span>
      <span>${escapeHtml(proj.name)}</span>
      <span class="pill-badge">(${proj.node_count}n · ${proj.edge_count}e)</span>
    `;
    btn.onclick = () => selectProject(proj.id);
    projectPills.appendChild(btn);
  });
  requestAnimationFrame(updateTraceCeiling);
}

function selectProject(projId) {
  currentProject = projId;
  loadWorld('developer', projId);
  renderProjectPills();
  pollActivation();
}

async function loadWorld(world, project = 'all') {
  currentWorld = world;
  currentProject = project;

  document.querySelectorAll('[data-world]').forEach(b => b.classList.toggle('active', b.dataset.world === world));

  if (worldEyebrow) {
    if (world === 'developer' && project !== 'all') {
      const p = availableProjects.find(x => x.id === project);
      worldEyebrow.textContent = (p ? p.name : project).toUpperCase();
    } else {
      worldEyebrow.textContent = WORLD_TITLES[world] || 'UNIVERSE';
    }
  }

  if (projectSubnav) {
    const showSubnav = (world === 'developer');
    projectSubnav.classList.toggle('hidden', !showSubnav);
    if (showSubnav && availableProjects.length === 0) {
      loadProjects();
    }
  }

  const url = '/api/graph?world=' + encodeURIComponent(world) +
              (world === 'developer' && project !== 'all' ? '&project=' + encodeURIComponent(project) : '');
  const res = await fetch(url, {cache: 'no-store'});
  graph = await res.json();
  nodeMap = new Map(graph.nodes.map(n => [n.id, n]));
  nodeCount.textContent = graph.counts.nodes;
  edgeCount.textContent = graph.counts.edges;
  details.classList.add('hidden');
  requestAnimationFrame(updateTraceCeiling);
}

let cy = 0, sy = 0, cx = 0, sx = 0;
let halfW = 0, halfH = 0, baseScale = 0;
let velX = 0, velY = 0;
let lastMoveTime = 0;
let screenMap = {};

function updateProjectionParams() {
  cy = Math.cos(angleY); sy = Math.sin(angleY);
  cx = Math.cos(angleX); sx = Math.sin(angleX);
  halfW = innerWidth / 2;
  halfH = innerHeight / 2;
  baseScale = Math.min(innerWidth, innerHeight) * 0.17 * zoom;
}

function rotatePointInto(n, out) {
  const x = n.x, y = n.y, z = n.z;
  const x1 = x * cy - z * sy;
  const z1 = x * sy + z * cy;
  const y1 = y * cx - z1 * sx;
  const z2 = y * sx + z1 * cx;
  const depth = z2 + 7.5;
  const scale = baseScale / Math.max(depth * 0.15, 0.7);
  out.x = halfW + x1 * scale;
  out.y = halfH + y1 * scale;
  out.z = z2;
  out.scale = scale;
}

function draw() {
  ctx.clearRect(0, 0, innerWidth, innerHeight);

  if (!dragging) {
    if (Math.abs(velX) > 0.0001 || Math.abs(velY) > 0.0001) {
      angleY += velX * 0.001;
      angleX += velY * 0.001;
      angleX = Math.max(-1.2, Math.min(1.2, angleX));
      velX *= 0.92;
      velY *= 0.92;
    } else if (autoRotate) {
      angleY += 0.0008;
    }
  }

  updateProjectionParams();

  const nodes = graph.nodes;
  const numNodes = nodes.length;
  if (projected.length !== numNodes) {
    projected = new Array(numNodes);
    for (let i = 0; i < numNodes; i++) projected[i] = {node: null, x: 0, y: 0, z: 0, scale: 0};
  }

  screenMap = {};
  for (let i = 0; i < numNodes; i++) {
    const n = nodes[i];
    const p = projected[i];
    p.node = n;
    rotatePointInto(n, p);
    screenMap[n.id] = p;
  }

  // 1. Batch passive edges into a single GPU path
  ctx.strokeStyle = 'rgba(122,154,210,.12)';
  ctx.lineWidth = 0.55;
  ctx.beginPath();
  let hasPassive = false;
  const edges = graph.edges;
  const numEdges = edges.length;
  for (let i = 0; i < numEdges; i++) {
    const edge = edges[i];
    if (activeRefs.has(edge.source_ref) && activeRefs.has(edge.target_ref)) continue;
    const a = screenMap[edge.source], b = screenMap[edge.target];
    if (!a || !b) continue;
    ctx.moveTo(a.x, a.y);
    ctx.lineTo(b.x, b.y);
    hasPassive = true;
  }
  if (hasPassive) ctx.stroke();

  // 2. Batch active glowing edges into a single GPU path
  ctx.strokeStyle = 'rgba(117,235,255,.7)';
  ctx.lineWidth = 1.35;
  ctx.beginPath();
  let hasActive = false;
  for (let i = 0; i < numEdges; i++) {
    const edge = edges[i];
    if (!activeRefs.has(edge.source_ref) || !activeRefs.has(edge.target_ref)) continue;
    const a = screenMap[edge.source], b = screenMap[edge.target];
    if (!a || !b) continue;
    ctx.moveTo(a.x, a.y);
    ctx.lineTo(b.x, b.y);
    hasActive = true;
  }
  if (hasActive) ctx.stroke();

  // 3. Render stars with multi-layered celestial glow (60-120fps with zero blur lag)
  projected.sort((a, b) => a.z - b.z);
  const now = performance.now() / 1000;

  for (let i = 0; i < numNodes; i++) {
    const p = projected[i];
    const n = p.node;
    if (!n) continue;
    const active = activeRefs.has(n.ref);
    const base = colors[n.node_type] || colors.node;
    const depthAlpha = Math.max(0.25, Math.min(1, (p.z + 5) / 8));

    if (active) {
      const pulse = Math.sin(now * 4);
      const r = 4.2 + pulse * 0.75;
      // Outer pulsating aura
      ctx.globalAlpha = 0.22 + pulse * 0.08;
      ctx.fillStyle = base;
      ctx.beginPath();
      ctx.arc(p.x, p.y, r * 3.2, 0, Math.PI * 2);
      ctx.fill();

      // Mid glow halo
      ctx.globalAlpha = 0.48;
      ctx.beginPath();
      ctx.arc(p.x, p.y, r * 1.8, 0, Math.PI * 2);
      ctx.fill();

      // Core star
      ctx.globalAlpha = 1.0;
      ctx.beginPath();
      ctx.arc(p.x, p.y, r, 0, Math.PI * 2);
      ctx.fill();

      // Pinpoint radiant center
      ctx.fillStyle = '#ffffff';
      ctx.globalAlpha = 0.88;
      ctx.beginPath();
      ctx.arc(p.x, p.y, Math.max(1.2, r * 0.42), 0, Math.PI * 2);
      ctx.fill();
    } else {
      const r = (n.node_type === 'entity' ? 2.2 : 1.65);
      // Soft depth aura
      ctx.globalAlpha = depthAlpha * 0.2;
      ctx.fillStyle = base;
      ctx.beginPath();
      ctx.arc(p.x, p.y, r * 2.2, 0, Math.PI * 2);
      ctx.fill();

      // Crisp star core
      ctx.globalAlpha = depthAlpha * 0.92;
      ctx.beginPath();
      ctx.arc(p.x, p.y, r, 0, Math.PI * 2);
      ctx.fill();
    }
  }
  ctx.globalAlpha = 1;
  requestAnimationFrame(draw);
}
requestAnimationFrame(draw);

function inspectAt(x, y) {
  let best = null, distance = 18;
  for (let i = 0; i < projected.length; i++) {
    const p = projected[i];
    if (!p || !p.node) continue;
    const d = Math.hypot(p.x - x, p.y - y);
    if (d < distance) { best = p.node; distance = d; }
  }
  if (!best) return;
  document.getElementById('detailWorld').textContent = best.world_label;
  document.getElementById('detailTitle').textContent = best.label;
  const bits = [best.node_type, best.subtype, best.lifecycle_state, best.authority_class].filter(Boolean);
  document.getElementById('detailMeta').textContent = bits.join(' · ');
  document.getElementById('detailText').textContent = best.statement || best.description || 'No additional text on this node.';
  document.getElementById('detailRef').textContent = best.ref;
  details.classList.remove('hidden');
}

canvas.addEventListener('pointerdown', e => {
  dragging = true;
  velX = 0; velY = 0;
  lastX = e.clientX; lastY = e.clientY;
  lastMoveTime = performance.now();
  canvas.setPointerCapture(e.pointerId);
});

canvas.addEventListener('pointermove', e => {
  if (!dragging) return;
  const now = performance.now();
  const dt = Math.max(1, now - lastMoveTime);
  const dx = e.clientX - lastX;
  const dy = e.clientY - lastY;
  angleY += dx * 0.0075;
  angleX += dy * 0.0075;
  angleX = Math.max(-1.2, Math.min(1.2, angleX));
  velX = (dx / dt) * 14;
  velY = (dy / dt) * 14;
  lastX = e.clientX; lastY = e.clientY;
  lastMoveTime = now;
});

canvas.addEventListener('pointerup', e => {
  const moved = Math.hypot(e.clientX - lastX, e.clientY - lastY);
  dragging = false;
  if (moved < 5) inspectAt(e.clientX, e.clientY);
});
canvas.addEventListener('click', e => { if (!dragging) inspectAt(e.clientX, e.clientY); });
canvas.addEventListener('wheel', e => { e.preventDefault(); zoom *= e.deltaY > 0 ? .92 : 1.08; zoom = Math.max(.45, Math.min(2.4, zoom)); }, {passive:false});

document.getElementById('closeDetails').onclick = () => details.classList.add('hidden');
document.querySelectorAll('[data-world]').forEach(b => b.onclick = () => loadWorld(b.dataset.world));
document.getElementById('rotationToggle').onclick = e => { autoRotate = !autoRotate; e.target.textContent = autoRotate ? 'Pause rotation' : 'Resume rotation'; };
document.getElementById('traceToggle').onclick = () => {
  trace.classList.toggle('collapsed');
  traceChevron.textContent = trace.classList.contains('collapsed') ? '⌃' : '⌄';
};

function row(left, right) {
  return '<div class="trace-row"><b>' + escapeHtml(left) + '</b><span>' + escapeHtml(right || '') + '</span></div>';
}
function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}
function formatTime(iso) {
  if (!iso) return '';
  try {
    const d = new Date(iso);
    if (isNaN(d.getTime())) return '';
    return d.toTimeString().slice(0, 8);
  } catch (_) { return ''; }
}
function eventText(e) {
  const parts = [
    e.action,
    e.resource_ref,
    e.candidate_ref,
    e.decision || e.result || e.lifecycle_state || e.status
  ].filter(Boolean);
  return parts.join(' · ');
}
function eventRow(e) {
  const time = formatTime(e.occurred_at);
  const tagClass = 'trace-tag ' + (e.event_type || '').replace(/\./g, '-');
  return '<div class="trace-row trace-event-row">' +
    (time ? '<time class="trace-time">' + escapeHtml(time) + '</time>' : '<time class="trace-time"></time>') +
    '<b><span class="' + escapeHtml(tagClass) + '">' + escapeHtml(e.event_type) + '</span></b>' +
    '<span>' + escapeHtml(eventText(e)) + '</span></div>';
}

let lastSummaryHtml = '';
let lastEventsKey = '';
let lastPillsKey = '';

async function pollActivation() {
  try {
    const pParam = (currentWorld === 'developer' && currentProject && currentProject !== 'all') ? ('?project=' + encodeURIComponent(currentProject)) : '';
    const res = await fetch('/api/activation' + pParam, {cache:'no-store'});
    const a = await res.json();
    activeRefs = new Set(a.selected_refs || []);
    activeRoles = a.roles || {};
    activeProjectId = a.active_project_id || null;
    activeLiveProjectIds = new Set(a.live_project_ids || (a.active_project_id ? [a.active_project_id] : []));
    if (activeCount.textContent !== String(activeRefs.size)) {
      activeCount.textContent = activeRefs.size;
    }
    const isLive = !!a.connected && (activeRefs.size > 0 || (a.events && a.events.length > 0));
    liveDot.classList.toggle('live', isLive);
    const newStatus = a.connected ? (activeRefs.size ? 'LIVE BINDING' : 'WATCHER CONNECTED') : 'READ-ONLY';
    if (statusText.textContent !== newStatus) {
      statusText.textContent = newStatus;
    }

    let displayProject = (a.active_project_id || 'cosmos').toUpperCase();
    if (a.active_project_id === 'all') {
      displayProject = 'ALL WORLDS (MULTI-PROJECT)';
    } else if (currentProject && currentProject !== 'all') {
      const p = availableProjects.find(x => x.id === currentProject);
      if (p) displayProject = p.name.toUpperCase();
    }

    const newSummary = a.connected
      ? row('Objective', a.objective || 'Observing project filesystem and semantic state') +
        row('Active Project', displayProject) +
        row('Episode', a.episode_id || 'ep-idle') +
        row('State', a.episode_state || 'running') +
        row('Bound Context', `${activeRefs.size} nodes`)
      : row('Runtime overlay', a.reason || 'Start Observatory with --runtime-db to light live bindings.');
    if (newSummary !== lastSummaryHtml) {
      lastSummaryHtml = newSummary;
      traceSummary.innerHTML = newSummary;
    }

    const events = a.events || [];
    const newEventsKey = `${events.length}:${events[0]?.occurred_at || ''}`;
    if (newEventsKey !== lastEventsKey) {
      lastEventsKey = newEventsKey;
      traceEvents.innerHTML = (events.length > 0)
        ? '<div class="trace-events-header">Observable Event Timeline (' + events.length + ' events)</div>' +
          events.map(eventRow).join('')
        : '<div class="trace-row"><b>Events stream</b><span style="color: #6a778e;">Awaiting next filesystem effect or runtime authorization decision…</span></div>';
    }

    if (a.binding_id && a.binding_id !== lastBindingId) {
      lastBindingId = a.binding_id;
      trace.classList.remove('collapsed'); traceChevron.textContent = '⌄';
      clearTimeout(traceTimer);
      traceTimer = setTimeout(() => { trace.classList.add('collapsed'); traceChevron.textContent = '⌃'; }, 7000);
    }
    if (currentWorld === 'developer') {
      const pillsKey = availableProjects.map(p => `${p.id}:${p.is_live}:${p.node_count}`).join('|') + `|${activeProjectId}|${currentProject}`;
      if (pillsKey !== lastPillsKey) {
        lastPillsKey = pillsKey;
        renderProjectPills();
      }
    }
  } catch (_) {
    liveDot.classList.remove('live'); statusText.textContent = 'READ-ONLY';
  }
  setTimeout(pollActivation, 1000);
}
loadWorld('all');
loadProjects();
pollActivation();
updateTraceCeiling();


