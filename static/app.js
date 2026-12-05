/* Project Echo Frontend Controller & Interactive Force-Directed Knowledge Graph */

const NODE_COLORS = {
  project: "#5b8cff",
  person: "#2dd4bf",
  team: "#a78bfa",
  decision: "#f59e0b",
  technology: "#38bdf8",
  document: "#94a3b8",
  event: "#f472b6",
};

const state = {
  role: "engineering_lead",
  roles: [],
  activeTab: "ask",
  documents: [],
  actions: [],
  conversations: [],
  activeConversationId: null,
  chatMessages: [],
  libraryDocs: [],
  libraryCategories: [],
  libraryView: "grid",
  libraryMaxBytes: 25 * 1024 * 1024,
  uploadQueue: [],
  docChatConversationId: null,
  mainGraph: null,
  miniGraph: null,
  selectedNodeId: null,
};

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function renderMarkdown(md) {
  const lines = String(md || "").split("\n");
  let html = "";
  let inList = false;

  const formatInline = (text) =>
    escapeHtml(text)
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/\*([^*]+)\*/g, "<em>$1</em>");

  for (const rawLine of lines) {
    const line = rawLine.trimEnd();
    if (!line.trim()) {
      if (inList) {
        html += "</ul>";
        inList = false;
      }
      continue;
    }
    if (/^#{1,3}\s+/.test(line)) {
      if (inList) { html += "</ul>"; inList = false; }
      html += `<h3>${formatInline(line.replace(/^#{1,3}\s+/, ""))}</h3>`;
    } else if (line.startsWith("> ")) {
      if (inList) { html += "</ul>"; inList = false; }
      html += `<blockquote>${formatInline(line.slice(2))}</blockquote>`;
    } else if (/^\s*[-*]\s+/.test(line)) {
      if (!inList) { html += "<ul>"; inList = true; }
      html += `<li>${formatInline(line.replace(/^\s*[-*]\s+/, ""))}</li>`;
    } else {
      if (inList) { html += "</ul>"; inList = false; }
      html += `<p>${formatInline(line)}</p>`;
    }
  }
  if (inList) html += "</ul>";
  return html;
}

function showToast(msg) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  setTimeout(() => el.classList.add("hidden"), 3400);
}

function getTraceHeaders(extra = {}) {
  const headers = { ...extra };
  if (state?.customUserId) {
    headers["X-Echo-User"] = state.customUserId;
  }
  return headers;
}

function syncSidebarAccountUI() {
  const uid = (state?.customUserId || "").trim();
  const labelEl = document.getElementById("sidebarUserLabel");
  if (labelEl) {
    labelEl.textContent = uid ? `User: ${uid} (${state.role})` : `Scope: ${state.role}`;
  }
  const openBtn = document.getElementById("openLoginBtn");
  if (openBtn) {
    openBtn.textContent = uid ? `👤 ${uid}` : "👤 Sign In / Account";
  }
  const loginRoleSel = document.getElementById("loginRoleSelect");
  if (loginRoleSel && loginRoleSel.options.length) {
    loginRoleSel.value = state.role;
  }
}

async function api(path, options = {}) {
  const res = await fetch(path, {
    ...options,
    headers: getTraceHeaders({ "Content-Type": "application/json", ...(options.headers || {}) }),
  });
  if (!res.ok) {
    const errText = await res.text();
    throw new Error(errText || `HTTP ${res.status}`);
  }
  return res.json();
}

/* --- Interactive Force-Directed Canvas Graph --- */
class ForceGraphCanvas {
  constructor(canvas, options = {}) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.onSelectNode = options.onSelectNode || (() => {});
    this.nodes = [];
    this.edges = [];
    this.nodeMap = new Map();
    this.allowedTypes = new Set(["project", "person", "team", "decision", "technology", "document", "event"]);
    this.zoom = 1;
    this.panX = 0;
    this.panY = 0;
    this.draggingNode = null;
    this.panning = false;
    this.lastMouse = { x: 0, y: 0 };
    this.hoverNode = null;
    this.selectedId = null;
    this.rafId = null;
    this.alpha = 1.0;
    this._bindEvents();
  }

  setData(rawNodes, rawEdges) {
    const w = this.canvas.width;
    const h = this.canvas.height;
    const oldMap = this.nodeMap;
    this.nodes = rawNodes.map((n, idx) => {
      const prev = oldMap.get(n.id);
      const angle = (idx / Math.max(1, rawNodes.length)) * Math.PI * 2;
      const radius = Math.min(w, h) * 0.32;
      return {
        ...n,
        x: prev ? prev.x : w / 2 + Math.cos(angle) * radius + (Math.random() - 0.5) * 30,
        y: prev ? prev.y : h / 2 + Math.sin(angle) * radius + (Math.random() - 0.5) * 30,
        vx: 0,
        vy: 0,
        r: n.node_type === "project" ? 13 : n.node_type === "decision" ? 11 : n.node_type === "document" ? 8 : 10,
      };
    });
    this.nodeMap = new Map(this.nodes.map((n) => [n.id, n]));
    this.edges = rawEdges.filter((e) => this.nodeMap.has(e.source) && this.nodeMap.has(e.target));
    this.alpha = 1.0;
    this.start();
  }

  setAllowedTypes(typesSet) {
    this.allowedTypes = typesSet;
    this.alpha = Math.max(this.alpha, 0.35);
    this.draw();
  }

  screenToWorld(sx, sy) {
    return {
      x: (sx - this.canvas.width / 2 - this.panX) / this.zoom + this.canvas.width / 2,
      y: (sy - this.canvas.height / 2 - this.panY) / this.zoom + this.canvas.height / 2,
    };
  }

  _getCanvasPos(evt) {
    const rect = this.canvas.getBoundingClientRect();
    const scaleX = this.canvas.width / rect.width;
    const scaleY = this.canvas.height / rect.height;
    return {
      x: (evt.clientX - rect.left) * scaleX,
      y: (evt.clientY - rect.top) * scaleY,
    };
  }

  _findNodeAt(wx, wy) {
    for (let i = this.nodes.length - 1; i >= 0; i--) {
      const n = this.nodes[i];
      if (!this.allowedTypes.has(n.node_type)) continue;
      const dx = n.x - wx;
      const dy = n.y - wy;
      if (dx * dx + dy * dy <= (n.r + 6) * (n.r + 6)) return n;
    }
    return null;
  }

  _bindEvents() {
    this.canvas.addEventListener("mousedown", (e) => {
      const pos = this._getCanvasPos(e);
      const world = this.screenToWorld(pos.x, pos.y);
      const hit = this._findNodeAt(world.x, world.y);
      this.lastMouse = pos;
      if (hit) {
        this.draggingNode = hit;
        this.selectedId = hit.id;
        this.onSelectNode(hit);
        this.alpha = Math.max(this.alpha, 0.3);
      } else {
        this.panning = true;
      }
    });

    window.addEventListener("mousemove", (e) => {
      if (this.draggingNode) {
        const pos = this._getCanvasPos(e);
        const world = this.screenToWorld(pos.x, pos.y);
        this.draggingNode.x = world.x;
        this.draggingNode.y = world.y;
        this.draggingNode.vx = 0;
        this.draggingNode.vy = 0;
        this.draw();
      } else if (this.panning) {
        const pos = this._getCanvasPos(e);
        this.panX += pos.x - this.lastMouse.x;
        this.panY += pos.y - this.lastMouse.y;
        this.lastMouse = pos;
        this.draw();
      }
    });

    this.canvas.addEventListener("mousemove", (e) => {
      if (this.draggingNode || this.panning) return;
      const pos = this._getCanvasPos(e);
      const world = this.screenToWorld(pos.x, pos.y);
      const hit = this._findNodeAt(world.x, world.y);
      if (hit !== this.hoverNode) {
        this.hoverNode = hit;
        this.canvas.style.cursor = hit ? "pointer" : "grab";
        this.draw();
      }
    });

    window.addEventListener("mouseup", () => {
      this.draggingNode = null;
      this.panning = false;
    });

    this.canvas.addEventListener(
      "wheel",
      (e) => {
        e.preventDefault();
        const factor = e.deltaY < 0 ? 1.1 : 0.9;
        this.zoom = Math.max(0.35, Math.min(2.6, this.zoom * factor));
        this.draw();
      },
      { passive: false }
    );
  }

  tick() {
    const visible = this.nodes.filter((n) => this.allowedTypes.has(n.node_type));
    const cx = this.canvas.width / 2;
    const cy = this.canvas.height / 2;

    // Repulsion
    for (let i = 0; i < visible.length; i++) {
      const a = visible[i];
      for (let j = i + 1; j < visible.length; j++) {
        const b = visible[j];
        let dx = a.x - b.x;
        let dy = a.y - b.y;
        let distSq = dx * dx + dy * dy + 0.1;
        if (distSq > 90000) continue;
        const force = (1650 / distSq) * this.alpha;
        const dist = Math.sqrt(distSq);
        dx /= dist;
        dy /= dist;
        a.vx += dx * force;
        a.vy += dy * force;
        b.vx -= dx * force;
        b.vy -= dy * force;
      }
    }

    // Spring edges
    for (const edge of this.edges) {
      const s = this.nodeMap.get(edge.source);
      const t = this.nodeMap.get(edge.target);
      if (!s || !t || !this.allowedTypes.has(s.node_type) || !this.allowedTypes.has(t.node_type)) continue;
      const dx = t.x - s.x;
      const dy = t.y - s.y;
      const dist = Math.sqrt(dx * dx + dy * dy) || 1;
      const targetLen = edge.relation === "CONFLICTS_WITH" || edge.relation === "SUPERSEDES" ? 130 : 95;
      const pull = (dist - targetLen) * 0.03 * this.alpha;
      const fx = (dx / dist) * pull;
      const fy = (dy / dist) * pull;
      s.vx += fx;
      s.vy += fy;
      t.vx -= fx;
      t.vy -= fy;
    }

    // Center gravity & integration
    for (const n of visible) {
      if (n === this.draggingNode) continue;
      n.vx += (cx - n.x) * 0.012 * this.alpha;
      n.vy += (cy - n.y) * 0.012 * this.alpha;
      n.vx *= 0.82;
      n.vy *= 0.82;
      n.x += n.vx;
      n.y += n.vy;
    }

    this.alpha = Math.max(0.02, this.alpha * 0.985);
  }

  draw() {
    const ctx = this.ctx;
    const w = this.canvas.width;
    const h = this.canvas.height;
    ctx.clearRect(0, 0, w, h);

    ctx.save();
    ctx.translate(w / 2 + this.panX, h / 2 + this.panY);
    ctx.scale(this.zoom, this.zoom);
    ctx.translate(-w / 2, -h / 2);

    const activeId = this.hoverNode?.id || this.selectedId;
    const connectedIds = new Set();
    if (activeId) {
      connectedIds.add(activeId);
      for (const e of this.edges) {
        if (e.source === activeId) connectedIds.add(e.target);
        if (e.target === activeId) connectedIds.add(e.source);
      }
    }

    // Draw edges
    for (const edge of this.edges) {
      const s = this.nodeMap.get(edge.source);
      const t = this.nodeMap.get(edge.target);
      if (!s || !t || !this.allowedTypes.has(s.node_type) || !this.allowedTypes.has(t.node_type)) continue;

      const isHighlighted = !activeId || edge.source === activeId || edge.target === activeId;
      ctx.save();
      ctx.beginPath();
      if (edge.relation === "CONFLICTS_WITH") {
        ctx.strokeStyle = isHighlighted ? "#f43f5e" : "rgba(244, 63, 94, 0.2)";
        ctx.setLineDash([5, 4]);
        ctx.lineWidth = 2;
      } else if (edge.relation === "SUPERSEDES") {
        ctx.strokeStyle = isHighlighted ? "#f59e0b" : "rgba(245, 158, 11, 0.22)";
        ctx.setLineDash([4, 3]);
        ctx.lineWidth = 1.8;
      } else {
        ctx.strokeStyle = isHighlighted ? "rgba(147, 164, 196, 0.55)" : "rgba(147, 164, 196, 0.12)";
        ctx.lineWidth = isHighlighted && activeId ? 1.6 : 1;
      }
      ctx.moveTo(s.x, s.y);
      ctx.lineTo(t.x, t.y);
      ctx.stroke();

      if (activeId && (edge.source === activeId || edge.target === activeId)) {
        const mx = (s.x + t.x) / 2;
        const my = (s.y + t.y) / 2;
        ctx.fillStyle = "#cbd5e1";
        ctx.font = "9px Inter, sans-serif";
        ctx.textAlign = "center";
        ctx.fillText(edge.relation, mx, my - 3);
      }
      ctx.restore();
    }

    // Draw nodes
    for (const n of this.nodes) {
      if (!this.allowedTypes.has(n.node_type)) continue;
      const dimmed = activeId && !connectedIds.has(n.id);
      const color = NODE_COLORS[n.node_type] || "#94a3b8";

      ctx.save();
      ctx.globalAlpha = dimmed ? 0.25 : 1;
      ctx.beginPath();
      ctx.arc(n.x, n.y, n.r, 0, Math.PI * 2);
      ctx.fillStyle = color;
      ctx.fill();

      if (n.id === this.selectedId || n.id === this.hoverNode?.id) {
        ctx.lineWidth = 3;
        ctx.strokeStyle = "#ffffff";
        ctx.stroke();
      } else {
        ctx.lineWidth = 1.2;
        ctx.strokeStyle = "#0b1020";
        ctx.stroke();
      }

      ctx.fillStyle = "#e2e8f0";
      ctx.font = n.node_type === "project" ? "600 11px Inter, sans-serif" : "10px Inter, sans-serif";
      ctx.textAlign = "center";
      const label = n.label.length > 26 ? n.label.slice(0, 24) + "…" : n.label;
      ctx.fillText(label, n.x, n.y + n.r + 12);
      ctx.restore();
    }

    ctx.restore();
  }

  start() {
    if (this.rafId) cancelAnimationFrame(this.rafId);
    let steps = 0;
    const loop = () => {
      if (steps < 180 || this.draggingNode) {
        this.tick();
        this.draw();
        steps++;
        this.rafId = requestAnimationFrame(loop);
      } else {
        this.draw();
        this.rafId = null;
      }
    };
    this.rafId = requestAnimationFrame(loop);
  }
}

/* --- Data Loaders & Renderers --- */
async function loadRoles() {
  state.roles = await api("/api/roles");
  const select = document.getElementById("roleSelect");
  select.innerHTML = state.roles
    .map((r) => `<option value="${escapeHtml(r.role)}">${escapeHtml(r.label)}</option>`)
    .join("");
  select.value = state.role;
}

async function refreshAll() {
  const role = state.role;
  const [ov, graph, decs, evo, confs, disc, docs, audit, acts, analytics, convs, chatCfg] = await Promise.all([
    api(`/api/overview?role=${role}`),
    api(`/api/graph?role=${role}`),
    api(`/api/decisions?role=${role}`),
    api(`/api/evolution?role=${role}`),
    api(`/api/conflicts?role=${role}`),
    api(`/api/discoveries?role=${role}`),
    api(`/api/documents?role=${role}`),
    api("/api/audit?limit=30"),
    api(`/api/actions?role=${role}`),
    api(`/api/analytics?role=${role}`),
    api(`/api/conversations?role=${role}`),
    api("/api/chat/config"),
  ]);

  renderOverview(ov);
  state.mainGraph.setData(graph.nodes, graph.edges);
  renderDecisions(decs.decisions);
  renderEvolution(evo.tracks);
  renderConflicts(confs.conflicts);
  renderDiscoveries(disc.discoveries);
  state.documents = docs.documents;
  renderDocuments(docs.documents);
  renderAuditLogs(audit.logs);
  state.actions = acts.actions || [];
  renderActions();
  renderAnalytics(analytics);
  renderConversationsList(convs.conversations || [], chatCfg);
  await loadLibrary();
}

function renderOverview(ov) {
  const m = ov.metrics;
  const r = ov.role;
  document.getElementById("roleBannerText").innerHTML =
    `<strong>${escapeHtml(r.label)}</strong> — ${escapeHtml(r.description)}`;

  const redactedTotal = m.documents_redacted;
  const redBadge = document.getElementById("redactedBadge");
  if (redactedTotal > 0) {
    redBadge.textContent = `🔒 ${redactedTotal} restricted/confidential record(s) hidden by RBAC`;
    redBadge.classList.remove("hidden");
  } else {
    redBadge.classList.add("hidden");
  }

  document.getElementById("kpiDocs").textContent = m.documents_visible;
  document.getElementById("kpiDocsSub").textContent =
    redactedTotal > 0 ? `${redactedTotal} redacted for role` : "Full clearance active";
  document.getElementById("kpiGraph").textContent = `${m.graph_nodes} / ${m.graph_edges}`;
  document.getElementById("kpiGraphSub").textContent = "Entities / Relationships";
  document.getElementById("kpiDecisions").textContent = m.decisions_count;
  document.getElementById("kpiEvolution").textContent = `${m.claims_active} / ${m.claims_superseded}`;
  document.getElementById("kpiConflicts").textContent = m.open_conflicts;
  document.getElementById("conflictTabBadge").textContent = m.open_conflicts;
  document.getElementById("actionsTabBadge").textContent = m.open_actions ?? 0;
  document.getElementById("kpiDiscoveries").textContent = m.discoveries_count;

  const confCard = document.getElementById("kpiConflictCard");
  confCard.classList.toggle("has-alerts", m.open_conflicts > 0);

  if (ov.memory_health) {
    const mh = ov.memory_health;
    const mhBadge = document.getElementById("memoryHealthBadge");
    mhBadge.textContent = `Memory Health: ${mh.score}% (Grade ${mh.grade})`;
    mhBadge.className = `badge ${mh.score >= 80 ? "active" : mh.score >= 60 ? "medium" : "high"}`;
  }

  updateLLMStatusUI(ov.llm);
  syncSidebarAccountUI();
}

function updateLLMStatusUI(llm) {
  const dot = document.getElementById("llmStatusDot");
  const txt = document.getElementById("llmStatusText");
  if (llm.active_provider === "adaption") {
    dot.classList.add("cloud");
    txt.textContent = `TRACE AI • ${llm.adaption_model}`;
  } else if (llm.active_provider === "gemini") {
    dot.classList.add("cloud");
    txt.textContent = `TRACE AI • ${llm.gemini_model}`;
  } else if (llm.active_provider === "openai") {
    dot.classList.add("cloud");
    txt.textContent = `TRACE AI • ${llm.openai_model}`;
  } else {
    dot.classList.remove("cloud");
    txt.textContent = "TRACE Offline Engine";
  }
}

function renderActions() {
  const filter = document.getElementById("actionFilterSelect").value;
  const items = state.actions.filter((a) => filter === "all" || a.status === filter);
  const el = document.getElementById("actionsList");
  if (!items.length) {
    el.innerHTML = `<p class="muted small">No action items match this filter for your role.</p>`;
    return;
  }
  el.innerHTML = items
    .map(
      (a) => `
    <div class="mini-card" style="${a.status === "done" ? "opacity:0.65;" : ""}">
      <div class="mini-card-head">
        <label style="display:flex;align-items:flex-start;gap:8px;cursor:pointer;flex:1;">
          <input type="checkbox" ${a.status === "done" ? "checked" : ""} onchange="toggleActionStatus('${escapeHtml(a.id)}', this.checked ? 'done' : 'open')" style="margin-top:3px;" />
          <span style="${a.status === "done" ? "text-decoration:line-through;" : ""}"><strong>${escapeHtml(a.task)}</strong></span>
        </label>
        <span class="badge ${escapeHtml(a.priority)}">${escapeHtml(a.priority.toUpperCase())}</span>
      </div>
      <div class="small muted">
        Owner: ${escapeHtml(a.owner)} • ${escapeHtml(a.team)} Team
        ${a.due_date ? ` • Due: <code>${escapeHtml(a.due_date)}</code>` : ""}
        • Source: <strong>${escapeHtml(a.source_doc_id)}</strong>
      </div>
    </div>`
    )
    .join("");
}

window.toggleActionStatus = async function (actionId, status) {
  await api(`/api/actions/${encodeURIComponent(actionId)}/status`, {
    method: "POST",
    body: JSON.stringify({ status }),
  });
  showToast(status === "done" ? "Action marked completed." : "Action reopened.");
  await refreshAll();
};

async function loadBriefing() {
  const btn = document.getElementById("generateBriefingBtn");
  btn.disabled = true;
  btn.textContent = "Synthesizing...";
  try {
    const res = await api(`/api/briefing?role=${state.role}`);
    document.getElementById("briefingEngineBadge").textContent = res.engine_used;
    document.getElementById("briefingBody").innerHTML = renderMarkdown(res.briefing_markdown);
  } finally {
    btn.disabled = false;
    btn.textContent = "Refresh Briefing";
  }
}

async function inspectNode(node) {
  const box = document.getElementById("nodeInspector");
  box.innerHTML = `<p class="muted">Loading connections for ${escapeHtml(node.label)}...</p>`;
  try {
    const sub = await api(`/api/graph/neighbors/${encodeURIComponent(node.id)}?hops=1&role=${state.role}`);
    const center = sub.center;
    const neighbors = sub.nodes.filter((n) => n.id !== center.id);
    const propsHtml = Object.entries(center.properties || {})
      .map(([k, v]) => `<div><span class="muted">${escapeHtml(k)}:</span> ${escapeHtml(String(v))}</div>`)
      .join("");

    const edgesHtml = sub.edges
      .map((e) => {
        const otherId = e.source === center.id ? e.target : e.source;
        const other = sub.nodes.find((n) => n.id === otherId);
        const dir = e.source === center.id ? "→" : "←";
        return `<div class="mini-card">
          <div class="small"><strong>${escapeHtml(e.relation)}</strong> ${dir} ${escapeHtml(other ? other.label : otherId)}</div>
          ${e.doc_id ? `<div class="muted small">Source: ${escapeHtml(e.doc_id)} (${escapeHtml(e.timestamp || "")})</div>` : ""}
        </div>`;
      })
      .join("");

    box.innerHTML = `
      <div class="mini-card">
        <div class="mini-card-head">
          <strong>${escapeHtml(center.label)}</strong>
          <span class="badge">${escapeHtml(center.node_type)}</span>
        </div>
        <div class="small">${propsHtml || '<span class="muted">No extra metadata</span>'}</div>
      </div>
      <h4 class="mt-12">1-Hop Relationships (${neighbors.length} nodes)</h4>
      <div class="stack-list">${edgesHtml || '<p class="muted small">No visible edges.</p>'}</div>
    `;
  } catch (err) {
    box.innerHTML = `<p class="muted">Could not inspect node: ${escapeHtml(err.message)}</p>`;
  }
}

function renderDecisions(decisions) {
  const el = document.getElementById("decisionsList");
  if (!decisions.length) {
    el.innerHTML = `<div class="card"><p class="muted">No decision records visible for this role.</p></div>`;
    return;
  }
  el.innerHTML = decisions
    .map(
      (d) => `
    <div class="card">
      <div class="mini-card-head">
        <div>
          <h3>${escapeHtml(d.title)}</h3>
          <div class="muted small">${escapeHtml(d.project)} • ${escapeHtml(d.team)} Team • ${escapeHtml(d.timestamp)}</div>
        </div>
        <span class="badge ${escapeHtml(d.status)}">${escapeHtml(d.status.toUpperCase())}</span>
      </div>
      <p><strong>Why (Rationale):</strong> ${escapeHtml(d.rationale)}</p>
      ${
        d.alternatives?.length
          ? `<div class="small"><strong>Alternatives Rejected:</strong><ul>${d.alternatives
              .map((a) => `<li><strong>${escapeHtml(a.option)}:</strong> ${escapeHtml(a.reason_rejected)}</li>`)
              .join("")}</ul></div>`
          : ""
      }
      ${d.tradeoffs ? `<p class="small"><strong>Trade-offs:</strong> ${escapeHtml(d.tradeoffs)}</p>` : ""}
      <div class="entity-pills">
        <span class="entity-pill">Owner: ${escapeHtml(d.owner)}</span>
        ${d.approvers?.length ? `<span class="entity-pill">Approvers: ${escapeHtml(d.approvers.join(", "))}</span>` : ""}
        <span class="entity-pill">Source: ${escapeHtml(d.source_doc_id)}</span>
        <span class="badge ${escapeHtml(d.sensitivity)}">${escapeHtml(d.sensitivity)}</span>
      </div>
    </div>`
    )
    .join("");
}

function renderEvolution(tracks) {
  const el = document.getElementById("evolutionTracks");
  if (!tracks.length) {
    el.innerHTML = `<div class="card"><p class="muted">No evolutionary claims visible for this role.</p></div>`;
    return;
  }
  el.innerHTML = tracks
    .map(
      (t) => `
    <div class="evo-track">
      <div class="mini-card-head">
        <div>
          <h3>${escapeHtml(t.subject)} — <span class="muted">${escapeHtml(t.predicate)}</span></h3>
        </div>
        <span class="badge ${t.has_evolution ? "superseded" : "active"}">
          ${t.has_evolution ? `${t.versions.length} Versions Tracked` : "Single Verified Claim"}
        </span>
      </div>
      <div class="evo-timeline">
        ${t.versions
          .map(
            (v) => `
          <div class="evo-step ${escapeHtml(v.status)}">
            <div class="mini-card-head">
              <strong>${escapeHtml(v.value)}</strong>
              <span class="badge ${escapeHtml(v.status)}">${escapeHtml(v.status.toUpperCase())}</span>
            </div>
            <div class="small muted">
              Valid from <code>${escapeHtml(v.valid_from)}</code>
              ${v.valid_to ? `to <code>${escapeHtml(v.valid_to)}</code>` : "(current)"} •
              Source: <strong>${escapeHtml(v.doc_id)}</strong> (${escapeHtml(v.doc_title)}) by ${escapeHtml(v.author)}
            </div>
          </div>`
          )
          .join("")}
      </div>
    </div>`
    )
    .join("");
}

function renderConflicts(conflicts) {
  const el = document.getElementById("conflictsList");
  if (!conflicts.length) {
    el.innerHTML = `<div class="card"><p class="muted">No contradictions detected for your authorized scope.</p></div>`;
    return;
  }
  el.innerHTML = conflicts
    .map((c) => {
      const ca = c.claim_a;
      const cb = c.claim_b;
      return `
      <div class="card">
        <div class="mini-card-head">
          <div>
            <h3>${escapeHtml(c.subject)} • <span class="muted">${escapeHtml(c.predicate)}</span></h3>
            <p class="small">${escapeHtml(c.description)}</p>
          </div>
          <div>
            <span class="badge ${escapeHtml(c.severity)}">${escapeHtml(c.severity.toUpperCase())}</span>
            <span class="badge ${escapeHtml(c.status)}">${escapeHtml(c.status.toUpperCase())}</span>
          </div>
        </div>
        <div class="conflict-compare">
          <div class="conflict-side">
            <div class="small muted">Claim A (${ca ? `${escapeHtml(ca.doc_id)} • ${escapeHtml(ca.valid_from)}` : ""})</div>
            <strong>${ca ? escapeHtml(ca.value) : "-"}</strong>
            <div class="small muted mt-12">${ca ? `${escapeHtml(ca.doc_title)} (${escapeHtml(ca.author)})` : ""}</div>
          </div>
          <div class="conflict-side">
            <div class="small muted">Claim B (${cb ? `${escapeHtml(cb.doc_id)} • ${escapeHtml(cb.valid_from)}` : ""})</div>
            <strong>${cb ? escapeHtml(cb.value) : "-"}</strong>
            <div class="small muted mt-12">${cb ? `${escapeHtml(cb.doc_title)} (${escapeHtml(cb.author)})` : ""}</div>
          </div>
        </div>
        ${
          c.status === "open"
            ? `<div class="conflict-actions">
                <button class="primary-btn compact" onclick="resolveConflict('${escapeHtml(c.id)}', 'supersede_older')">Supersede Older Claim</button>
                <button class="ghost-btn compact" onclick="resolveConflict('${escapeHtml(c.id)}', 'contextual')">Keep Both (Separate Contexts)</button>
              </div>`
            : `<div class="small muted">Resolution: ${escapeHtml(c.resolution_note || c.status)}</div>`
        }
      </div>`;
    })
    .join("");
}

window.resolveConflict = async function (conflictId, resolution) {
  await api(`/api/conflicts/${encodeURIComponent(conflictId)}/resolve`, {
    method: "POST",
    body: JSON.stringify({ resolution, note: "" }),
  });
  showToast("Conflict resolved & memory evolution updated.");
  await refreshAll();
};

function renderDiscoveries(discoveries) {
  const el = document.getElementById("discoveriesList");
  if (!discoveries.length) {
    el.innerHTML = `<div class="card"><p class="muted">No proactive discoveries available yet.</p></div>`;
    return;
  }
  el.innerHTML = discoveries
    .map(
      (ins) => `
    <div class="card">
      <div class="mini-card-head">
        <div>
          <div class="small muted">${escapeHtml(ins.category.replace("_", " ").toUpperCase())}</div>
          <h3>${escapeHtml(ins.title)}</h3>
        </div>
        <span class="badge ${escapeHtml(ins.severity)}">${escapeHtml(ins.severity.toUpperCase())}</span>
      </div>
      <p>${escapeHtml(ins.description)}</p>
      <p class="small"><strong>Recommended Action:</strong> ${escapeHtml(ins.recommendation)}</p>
      <div class="entity-pills">
        ${ins.related_entities.map((e) => `<span class="entity-pill">${escapeHtml(e)}</span>`).join("")}
        ${ins.related_doc_ids.map((d) => `<span class="badge">${escapeHtml(d)}</span>`).join("")}
      </div>
    </div>`
    )
    .join("");
}

function renderDocuments(docs) {
  const filter = (document.getElementById("docFilterInput").value || "").toLowerCase();
  const filtered = docs.filter(
    (d) =>
      !filter ||
      d.title.toLowerCase().includes(filter) ||
      d.content.toLowerCase().includes(filter) ||
      d.team.toLowerCase().includes(filter) ||
      d.id.toLowerCase().includes(filter)
  );
  const el = document.getElementById("documentsList");
  el.innerHTML = filtered
    .map(
      (d) => `
    <div class="mini-card">
      <div class="mini-card-head">
        <strong>[${escapeHtml(d.id)}] ${escapeHtml(d.title)}</strong>
        <span class="badge ${escapeHtml(d.sensitivity)}">${escapeHtml(d.sensitivity)}</span>
      </div>
      <div class="small muted">${escapeHtml(d.source_type)} • ${escapeHtml(d.team)} Team • ${escapeHtml(d.author)} • ${escapeHtml(d.timestamp)}</div>
      <p class="small" style="margin:6px 0 0;">${escapeHtml(d.summary || d.content.slice(0, 180))}</p>
    </div>`
    )
    .join("");
}

function renderAnalytics(data) {
  const chartsEl = document.getElementById("analyticsCharts");
  const gapsEl = document.getElementById("analyticsGaps");
  if (!chartsEl || !gapsEl || !data) return;

  const renderBars = (title, obj) => {
    const entries = Object.entries(obj || {});
    const maxVal = Math.max(1, ...entries.map(([, v]) => v));
    return `
      <h4 class="mt-12">${escapeHtml(title)}</h4>
      ${entries
        .map(
          ([k, v]) => `
        <div class="bar-row">
          <span>${escapeHtml(k)}</span>
          <div class="bar-track"><div class="bar-fill" style="width:${Math.round((v / maxVal) * 100)}%"></div></div>
          <strong>${v}</strong>
        </div>`
        )
        .join("")}
    `;
  };

  const trendObj = {};
  for (const pt of data.monthly_trend || []) trendObj[pt.month] = pt.count;

  chartsEl.innerHTML =
    renderBars("By Source Channel", data.by_source) +
    renderBars("By Team", data.by_team) +
    renderBars("Monthly Memory Growth", trendObj);

  gapsEl.innerHTML = (data.information_gaps || []).length
    ? data.information_gaps
        .map(
          (g) => `<div class="mini-card">
            <div class="mini-card-head">
              <strong>${escapeHtml(g.type)}</strong>
              <span class="badge medium">${escapeHtml(g.entity)}</span>
            </div>
            <div class="small muted">${escapeHtml(g.detail)}</div>
          </div>`
        )
        .join("")
    : `<p class="muted small">No critical information gaps detected for your role.</p>`;
}

function renderAuditLogs(logs) {
  const el = document.getElementById("auditLogList");
  if (!logs.length) {
    el.innerHTML = `<p class="muted small">Ask a question in "Ask TRACE AI" to observe live RBAC &amp; privacy audit entries.</p>`;
    return;
  }
  el.innerHTML = logs
    .map(
      (l) => `
    <div class="mini-card">
      <div class="mini-card-head">
        <span class="badge">${escapeHtml(l.role)}</span>
        <span class="small muted">${escapeHtml(l.timestamp.slice(0, 19).replace("T", " "))}</span>
      </div>
      <div class="small">${escapeHtml(l.detail)}</div>
      ${l.redacted_count > 0 ? `<div class="small" style="color:var(--gold-deep);font-weight:600;">Withheld ${l.redacted_count} restricted doc(s)</div>` : ""}
    </div>`
    )
    .join("");
}

function renderConversationsList(convs, chatCfg) {
  state.conversations = convs;
  const sel = document.getElementById("conversationSelect");
  const prev = state.activeConversationId || "";
  sel.innerHTML =
    `<option value="">+ New Conversation</option>` +
    convs
      .map(
        (c) =>
          `<option value="${escapeHtml(c.id)}">${escapeHtml(c.title)} (${escapeHtml(c.model || "adaption")})</option>`
      )
      .join("");
  if (prev && convs.some((c) => c.id === prev)) {
    sel.value = prev;
    document.getElementById("deleteChatBtn").classList.remove("hidden");
  } else {
    sel.value = "";
    state.activeConversationId = null;
    document.getElementById("deleteChatBtn").classList.add("hidden");
  }
  if (chatCfg) {
    document.getElementById("chatConfigStatus").textContent = chatCfg.configured
      ? `🟢 Adaption Connected • ${chatCfg.model}`
      : `🔴 Adaption API Key Missing (.env)`;
  }
}

function renderChatThread() {
  const thread = document.getElementById("chatThread");
  thread.innerHTML = state.chatMessages
    .map(
      (m) => `
      <div class="chat-msg ${escapeHtml(m.sender)}">
        <div class="chat-msg-meta">
          <strong>${m.sender === "user" ? "You" : "TRACE AI (Adaption)"}</strong>
          <span>${escapeHtml(m.model || "")}</span>
        </div>
        <div class="markdown-body">${renderMarkdown(m.content)}</div>
      </div>`
    )
    .join("");
  thread.scrollTop = thread.scrollHeight;
}

function renderMemoryPanels(res) {
  const fBox = document.getElementById("followupsBox");
  const fList = document.getElementById("followupsList");
  if (res.suggested_followups?.length) {
    fBox.classList.remove("hidden");
    fList.innerHTML = res.suggested_followups
      .map((fq) => `<button type="button" class="chip-btn followup-chip">${escapeHtml(fq)}</button>`)
      .join("");
    fList.querySelectorAll(".followup-chip").forEach((btnEl) => {
      btnEl.addEventListener("click", async () => {
        document.getElementById("queryInput").value = btnEl.textContent;
        await runQuery(btnEl.textContent);
      });
    });
  } else {
    fBox.classList.add("hidden");
  }

  const gctx = res.graph_context || { nodes: [], edges: [], matched_entities: [] };
  document.getElementById("subgraphSummary").textContent = `${gctx.nodes.length} nodes / ${gctx.edges.length} edges`;
  state.miniGraph.setData(gctx.nodes, gctx.edges);
  document.getElementById("matchedEntitiesBar").innerHTML = (gctx.matched_entities || [])
    .map((e) => `<span class="entity-pill">${escapeHtml(e)}</span>`)
    .join("");
  document.getElementById("causalPathsBox").innerHTML = (res.causal_paths || []).length
    ? `<div class="small muted">Causal Graph Paths:</div>` +
      res.causal_paths.map((p) => `<div class="entity-pill" style="font-family:monospace;">${escapeHtml(p)}</div>`).join("")
    : "";

  const decEl = document.getElementById("queryDecisions");
  decEl.innerHTML = res.related_decisions?.length
    ? res.related_decisions
        .map(
          (d) => `<div class="mini-card">
            <div class="mini-card-head"><strong>${escapeHtml(d.title)}</strong><span class="badge ${escapeHtml(d.status)}">${escapeHtml(d.status)}</span></div>
            <div class="small">${escapeHtml(d.rationale)}</div>
            <div class="small muted mt-12">${escapeHtml(d.source_doc_id)} • Owner: ${escapeHtml(d.owner)}</div>
          </div>`
        )
        .join("")
    : `<p class="muted small">No formal Decision Records directly matched.</p>`;

  const evoEl = document.getElementById("queryEvolution");
  evoEl.innerHTML = res.evolution_notes?.length
    ? res.evolution_notes
        .map(
          (cl) => `<div class="mini-card">
            <div class="mini-card-head"><strong>${escapeHtml(cl.subject)} → ${escapeHtml(cl.predicate)}</strong><span class="badge ${escapeHtml(cl.status)}">${escapeHtml(cl.status)}</span></div>
            <div class="small">${escapeHtml(cl.value)}</div>
            <div class="small muted">${escapeHtml(cl.valid_from)} • ${escapeHtml(cl.doc_id)}</div>
          </div>`
        )
        .join("")
    : `<p class="muted small">No claim history matched.</p>`;

  const confEl = document.getElementById("queryConflicts");
  confEl.innerHTML = res.related_conflicts?.length
    ? res.related_conflicts
        .map(
          (cf) => `<div class="mini-card" style="border-color: rgba(244,63,94,0.5);">
            <div class="mini-card-head"><strong>⚠️ Conflict: ${escapeHtml(cf.subject)}</strong><span class="badge ${escapeHtml(cf.severity)}">${escapeHtml(cf.severity)}</span></div>
            <div class="small">${escapeHtml(cf.description)}</div>
          </div>`
        )
        .join("")
    : "";

  const citEl = document.getElementById("queryCitations");
  citEl.innerHTML = res.citations?.length
    ? res.citations
        .map(
          (c) => `<div class="mini-card">
            <div class="mini-card-head"><strong>[${escapeHtml(c.doc_id)}] ${escapeHtml(c.title)}</strong><span class="badge ${escapeHtml(c.sensitivity)}">${escapeHtml(c.sensitivity)}</span></div>
            <div class="small muted">${escapeHtml(c.timestamp)} • ${escapeHtml(c.team)} • ${escapeHtml(c.author)} (score ${c.score})</div>
            <div class="small" style="margin-top:4px;">${escapeHtml(c.excerpt)}</div>
          </div>`
        )
        .join("")
    : `<p class="muted small">No authorized citations matched.</p>`;
}

async function runQuery(question) {
  const btn = document.getElementById("askSubmitBtn");
  const errBanner = document.getElementById("chatErrorBanner");
  const loading = document.getElementById("chatLoadingIndicator");
  errBanner.classList.add("hidden");
  btn.disabled = true;
  btn.textContent = "Streaming...";
  loading.classList.remove("hidden");
  document.getElementById("queryResults").classList.remove("hidden");
  document.getElementById("queryInput").value = "";

  state.chatMessages.push({ sender: "user", content: question, model: "" });
  const assistantMsg = { sender: "assistant", content: "", model: "adaption" };
  state.chatMessages.push(assistantMsg);
  renderChatThread();

  try {
    const includeSuperseded = document.getElementById("includeSupersededToggle").checked;
    const useMemoryContext = document.getElementById("useMemoryContextToggle").checked;
    const resp = await fetch("/api/chat/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        message: question,
        conversation_id: state.activeConversationId,
        role: state.role,
        include_superseded: includeSuperseded,
        use_memory_context: useMemoryContext,
      }),
    });

    if (!resp.ok) {
      const errText = await resp.text();
      throw new Error(errText || `HTTP ${resp.status}`);
    }

    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let currentEvent = "message";

    while (true) {
      const { value, done } = await reader.read();
      if (done) {
        if (buffer.trim()) {
          lines_push_trailing: {
            const trailingLines = buffer.split("\n");
            buffer = "";
            for (const rawLine of trailingLines) {
              const line = rawLine.trimEnd();
              if (!line) {
                currentEvent = "message";
              } else if (line.startsWith("event:")) {
                currentEvent = line.slice(6).trim();
              } else if (line.startsWith("data:")) {
                try {
                  const payload = JSON.parse(line.slice(5).trim());
                  if (currentEvent === "delta") {
                    assistantMsg.content += payload.delta || "";
                  } else if (currentEvent === "done") {
                    state.activeConversationId = payload.conversation_id;
                    assistantMsg.model = payload.model || assistantMsg.model;
                    document.getElementById("answerEngineBadge").textContent = payload.engine_used;
                    const ev = payload.evaluation || {};
                    document.getElementById("answerEvalBadge").textContent =
                      `⏱ ${ev.response_time_ms ?? 1}ms • 🎯 ${ev.relevance_score ?? 0}% rel • ✅ ${ev.groundedness_score ?? 100}% grounded`;
                  } else if (currentEvent === "error") {
                    throw new Error(payload.message || `API Error (${payload.status || 502})`);
                  }
                } catch (e) {
                  if (e instanceof Error && currentEvent === "error") throw e;
                }
              }
            }
          }
        }
        break;
      }
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n");
      buffer = lines.pop() || "";

      for (const rawLine of lines) {
        const line = rawLine.trimEnd();
        if (!line) {
          currentEvent = "message";
          continue;
        }
        if (line.startsWith("event:")) {
          currentEvent = line.slice(6).trim();
          continue;
        }
        if (!line.startsWith("data:")) continue;
        const jsonStr = line.slice(5).trim();
        if (!jsonStr) continue;
        let payload;
        try {
          payload = JSON.parse(jsonStr);
        } catch {
          continue;
        }

        if (currentEvent === "meta") {
          state.activeConversationId = payload.conversation_id;
          assistantMsg.model = payload.model || "adaption";
          document.getElementById("chatLoadingText").textContent = `Streaming from Adaption (${assistantMsg.model})...`;
          document.getElementById("answerEngineBadge").textContent = `adaption (${assistantMsg.model})`;
          renderMemoryPanels(payload);
        } else if (currentEvent === "delta") {
          assistantMsg.content += payload.delta || "";
          renderChatThread();
        } else if (currentEvent === "done") {
          state.activeConversationId = payload.conversation_id;
          assistantMsg.model = payload.model || assistantMsg.model;
          document.getElementById("answerEngineBadge").textContent = payload.engine_used;
          const ev = payload.evaluation || {};
          document.getElementById("answerEvalBadge").textContent =
            `⏱ ${ev.response_time_ms ?? 1}ms • 🎯 ${ev.relevance_score ?? 0}% rel • ✅ ${ev.groundedness_score ?? 100}% grounded`;
          renderChatThread();
        } else if (currentEvent === "error") {
          throw new Error(payload.message || `API Error (${payload.status || 502})`);
        }
      }
    }

    // Fallback to synchronous /api/chat if SSE yielded no delta chunks
    if (!assistantMsg.content.trim()) {
      const syncRes = await api("/api/chat", {
        method: "POST",
        body: JSON.stringify({
          message: question,
          conversation_id: state.activeConversationId,
          role: state.role,
          include_superseded: includeSuperseded,
          use_memory_context: useMemoryContext,
        }),
      });
      state.activeConversationId = syncRes.conversation_id;
      assistantMsg.content = syncRes.answer;
      assistantMsg.model = syncRes.model;
      document.getElementById("answerEngineBadge").textContent = syncRes.engine_used;
      const ev = syncRes.evaluation || {};
      document.getElementById("answerEvalBadge").textContent =
        `⏱ ${ev.response_time_ms ?? 1}ms • 🎯 ${ev.relevance_score ?? 0}% rel • ✅ ${ev.groundedness_score ?? 100}% grounded`;
      renderMemoryPanels(syncRes);
      renderChatThread();
    }

    const [convs, chatCfg, audit] = await Promise.all([
      api(`/api/conversations?role=${state.role}`),
      api("/api/chat/config"),
      api("/api/audit?limit=30"),
    ]);
    renderConversationsList(convs.conversations || [], chatCfg);
    renderAuditLogs(audit.logs);
  } catch (err) {
    // Remove empty assistant placeholder if request failed; never fabricate fake AI response
    if (!assistantMsg.content) {
      state.chatMessages.pop();
    }
    renderChatThread();
    errBanner.textContent = `Adaption API Error: ${err.message}`;
    errBanner.classList.remove("hidden");
  } finally {
    loading.classList.add("hidden");
    btn.disabled = false;
    btn.textContent = "Send";
  }
}

/* --- Init & Event Wiring --- */
async function init() {
  state.customUserId = (localStorage.getItem("trace_user_id") || "").trim();
  state.mainGraph = new ForceGraphCanvas(document.getElementById("mainGraphCanvas"), {
    onSelectNode: inspectNode,
  });
  state.miniGraph = new ForceGraphCanvas(document.getElementById("miniGraphCanvas"));

  await loadRoles();
  const roleSel = document.getElementById("roleSelect");
  const loginRoleSel = document.getElementById("loginRoleSelect");
  if (roleSel && loginRoleSel) {
    loginRoleSel.innerHTML = roleSel.innerHTML;
    loginRoleSel.value = state.role;
  }
  await refreshAll();

  function activateTab(tab) {
    if (!tab) return;
    document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === tab));
    document.querySelectorAll(".sidebar-link").forEach((s) => s.classList.toggle("active", s.dataset.tab === tab));
    document.querySelectorAll(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `panel-${tab}`));
    state.activeTab = tab;
    if (tab === "graph") {
      state.mainGraph.alpha = 0.5;
      state.mainGraph.start();
    } else if (tab === "productivity") {
      loadBriefing();
    } else if (tab === "library") {
      loadLibrary();
    }
  }

  // Tabs & Sidebar navigation
  document.getElementById("mainTabs").addEventListener("click", (e) => {
    const btn = e.target.closest(".tab");
    if (btn) activateTab(btn.dataset.tab);
  });
  const sidebarEl = document.getElementById("traceSidebar");
  if (sidebarEl) {
    sidebarEl.addEventListener("click", (e) => {
      const btn = e.target.closest(".sidebar-link[data-tab]");
      if (btn) activateTab(btn.dataset.tab);
    });
  }

  // Account / User Scope Login modal
  function openAccountModal() {
    const modal = document.getElementById("loginModal");
    const uidIn = document.getElementById("loginUserIdInput");
    const lRoleSel = document.getElementById("loginRoleSelect");
    if (uidIn) uidIn.value = state.customUserId || "";
    if (lRoleSel) lRoleSel.value = state.role;
    if (modal) modal.classList.remove("hidden");
  }
  document.getElementById("openLoginBtn")?.addEventListener("click", openAccountModal);
  document.getElementById("sidebarLoginBtn")?.addEventListener("click", openAccountModal);

  document.getElementById("loginForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const uid = (document.getElementById("loginUserIdInput")?.value || "").trim();
    const roleVal = document.getElementById("loginRoleSelect")?.value || state.role;
    state.customUserId = uid;
    if (uid) localStorage.setItem("trace_user_id", uid);
    else localStorage.removeItem("trace_user_id");
    state.role = roleVal;
    if (roleSel) roleSel.value = roleVal;
    document.getElementById("loginModal")?.classList.add("hidden");
    await refreshAll();
    await loadLibrary();
    showToast(uid ? `Signed in as ${uid} (${roleVal})` : `Switched active role to ${roleVal}`);
  });

  document.getElementById("loginResetUserBtn")?.addEventListener("click", async () => {
    state.customUserId = "";
    localStorage.removeItem("trace_user_id");
    const uidIn = document.getElementById("loginUserIdInput");
    if (uidIn) uidIn.value = "";
    document.getElementById("loginModal")?.classList.add("hidden");
    await refreshAll();
    await loadLibrary();
    showToast("Cleared custom user ID; using default role scope.");
  });

  document.getElementById("generateBriefingBtn").addEventListener("click", loadBriefing);
  document.getElementById("actionFilterSelect").addEventListener("change", renderActions);

  // Forgotten Knowledge Discovery (Slide 05)
  async function runForgottenDiscovery(issue) {
    const btn = document.getElementById("forgottenSubmitBtn");
    btn.disabled = true;
    btn.textContent = "Searching History...";
    try {
      const current_project = document.getElementById("forgottenProject").value;
      const res = await api("/api/discoveries/forgotten", {
        method: "POST",
        body: JSON.stringify({ issue, current_project, role: state.role }),
      });
      const box = document.getElementById("forgottenResultBox");
      box.classList.remove("hidden");
      const topHist = res.similar_history?.[0];
      box.innerHTML = `
        <div class="forgotten-flow">
          <div class="forgotten-step">
            <div class="step-num">01 CURRENT ISSUE</div>
            <strong>${escapeHtml(res.current_project)}</strong>
            <div class="muted mt-12">${escapeHtml(res.current_issue)}</div>
          </div>
          <div class="forgotten-step">
            <div class="step-num">02 SIMILAR HISTORY</div>
            <strong>${topHist ? `[${escapeHtml(topHist.doc_id)}] ${escapeHtml(topHist.title)}` : "No match"}</strong>
            <div class="muted mt-12">${topHist ? `${escapeHtml(topHist.timestamp)} • ${escapeHtml(topHist.author)}` : ""}</div>
          </div>
          <div class="forgotten-step">
            <div class="step-num">03 CONNECT PROJECTS</div>
            <div>${(res.connected_projects || []).map((p) => `<span class="entity-pill">${escapeHtml(p)}</span>`).join(" ")}</div>
          </div>
          <div class="forgotten-step">
            <div class="step-num">04 EXPLAIN + CITE</div>
            <div>${renderMarkdown(res.explanation_with_citations)}</div>
          </div>
          <div class="forgotten-step" style="border-color: rgba(16,185,129,0.55);">
            <div class="step-num">05 RECOMMEND SOLUTION</div>
            <strong>${escapeHtml(res.recommended_solution)}</strong>
            <div class="muted mt-12">⏱ ${res.response_time_ms}ms • ${escapeHtml(res.engine_used)}</div>
          </div>
        </div>
      `;
    } finally {
      btn.disabled = false;
      btn.textContent = "Rediscover History";
    }
  }

  document.getElementById("forgottenForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const issue = document.getElementById("forgottenIssueInput").value.trim();
    if (issue) await runForgottenDiscovery(issue);
  });

  document.querySelectorAll(".forgotten-chip").forEach((chip) => {
    chip.addEventListener("click", async () => {
      const issue = chip.dataset.issue;
      document.getElementById("forgottenIssueInput").value = issue;
      await runForgottenDiscovery(issue);
    });
  });

  // Live AI Evaluation Suite (Slide 06)
  document.getElementById("runEvalBtn").addEventListener("click", async () => {
    const btn = document.getElementById("runEvalBtn");
    btn.disabled = true;
    btn.textContent = "Evaluating...";
    try {
      const ev = await api(`/api/evaluate?role=${state.role}`);
      const s = ev.summary;
      document.getElementById("evalResultsBox").innerHTML = `
        <div class="entity-pills" style="margin-bottom:12px;">
          <span class="badge active">Pass Rate: ${s.pass_rate_pct}% (${s.passed_cases}/${s.total_cases})</span>
          <span class="badge">Avg Latency: ${s.avg_response_time_ms}ms</span>
          <span class="badge">Avg Relevance: ${s.avg_relevance_pct}%</span>
          <span class="badge">Avg Groundedness: ${s.avg_groundedness_pct}%</span>
        </div>
        <div class="stack-list">
          ${ev.cases
            .map(
              (c) => `<div class="mini-card">
                <div class="mini-card-head">
                  <strong class="small">${escapeHtml(c.question)}</strong>
                  <span class="badge ${c.passed ? "active" : "high"}">${c.passed ? "PASS" : "MISS"}</span>
                </div>
                <div class="small muted">Expected: <code>${escapeHtml(c.expected_doc)}</code> • Cited: ${c.top_cited.map((d) => `<code>${escapeHtml(d)}</code>`).join(", ")} • ⏱ ${c.response_time_ms}ms</div>
              </div>`
            )
            .join("")}
        </div>
      `;
    } finally {
      btn.disabled = false;
      btn.textContent = "Run Evaluation Suite";
    }
  });

  // Role switch
  document.getElementById("roleSelect").addEventListener("change", async (e) => {
    state.role = e.target.value;
    state.activeConversationId = null;
    state.chatMessages = [];
    document.getElementById("queryResults").classList.add("hidden");
    document.getElementById("chatErrorBanner").classList.add("hidden");
    await refreshAll();
    showToast(`Switched RBAC role to ${e.target.options[e.target.selectedIndex].text}`);
  });

  // Saved conversation selector, New Chat & Delete
  document.getElementById("conversationSelect").addEventListener("change", async (e) => {
    const cid = e.target.value;
    document.getElementById("chatErrorBanner").classList.add("hidden");
    if (!cid) {
      state.activeConversationId = null;
      state.chatMessages = [];
      document.getElementById("queryResults").classList.add("hidden");
      document.getElementById("deleteChatBtn").classList.add("hidden");
      return;
    }
    const detail = await api(`/api/conversations/${encodeURIComponent(cid)}`);
    state.activeConversationId = cid;
    state.chatMessages = detail.messages || [];
    document.getElementById("queryResults").classList.remove("hidden");
    document.getElementById("deleteChatBtn").classList.remove("hidden");
    renderChatThread();
  });

  document.getElementById("newChatBtn").addEventListener("click", () => {
    state.activeConversationId = null;
    state.chatMessages = [];
    document.getElementById("conversationSelect").value = "";
    document.getElementById("deleteChatBtn").classList.add("hidden");
    document.getElementById("queryResults").classList.add("hidden");
    document.getElementById("chatErrorBanner").classList.add("hidden");
    document.getElementById("queryInput").focus();
  });

  document.getElementById("deleteChatBtn").addEventListener("click", async () => {
    if (!state.activeConversationId) return;
    await api(`/api/conversations/${encodeURIComponent(state.activeConversationId)}`, { method: "DELETE" });
    state.activeConversationId = null;
    state.chatMessages = [];
    document.getElementById("queryResults").classList.add("hidden");
    await refreshAll();
    showToast("Conversation deleted.");
  });

  // Query form + sample prompt chips
  document.getElementById("queryForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const q = document.getElementById("queryInput").value.trim();
    if (q) await runQuery(q);
  });

  document.querySelectorAll(".chip-btn[data-prompt]").forEach((chip) => {
    chip.addEventListener("click", async () => {
      const prompt = chip.dataset.prompt;
      document.getElementById("queryInput").value = prompt;
      await runQuery(prompt);
    });
  });

  // Ingest quick templates
  const INGEST_TEMPLATES = {
    conflict: {
      title: "Customer Success Q4 Launch FAQ",
      type: "document",
      team: "Product",
      sensitivity: "internal",
      author: "Priya Nair",
      content: "Project Atlas target launch date is November 15, 2026.\nCustomer Success guarantees uptime SLA of 99.95% for enterprise accounts.",
    },
    supersede: {
      title: "ADR-014: Increase Edge Gateway Rate Limit",
      type: "rfc_adr",
      team: "Platform",
      sensitivity: "internal",
      author: "Maya Lin",
      content: "Supersedes prior Edge Gateway rate limit.\nDecision: Raise Edge Gateway rate limit of 5,000 req/min for enterprise tenants.\nRationale: Holiday load tests showed 2,000 req/min throttled legitimate batch webhooks.\nAlternatives Considered: Per-endpoint static quotas - too complex to maintain.",
    },
    overlap: {
      title: "#product-ai-search: Vector Embedding Index Prototype",
      type: "chat",
      team: "Product",
      sensitivity: "team_restricted",
      author: "Sora Takahashi",
      content: "Sora Takahashi: Product team is prototyping semantic vector search with document embeddings and caching for Customer Portal help docs.\nAction: Evaluate embedding chunk size by December 15.",
    },
    meeting: {
      title: "Weekly Architecture & Security Sync",
      type: "meeting",
      team: "Security",
      sensitivity: "internal",
      author: "Carlos Mendez",
      content: "Reviewed Sentinel IAM JWT rotation metrics across EU and US regions.\nAction: Complete SOC2 evidence export for Sentinel IAM by December 18.\n- [ ] Verify automated RS256 key rollover alerts in PagerDuty",
    },
  };

  document.querySelectorAll(".chip-btn[data-template]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const tpl = INGEST_TEMPLATES[btn.dataset.template];
      if (!tpl) return;
      document.getElementById("ingestTitle").value = tpl.title;
      document.getElementById("ingestType").value = tpl.type;
      document.getElementById("ingestTeam").value = tpl.team;
      document.getElementById("ingestSensitivity").value = tpl.sensitivity;
      document.getElementById("ingestAuthor").value = tpl.author;
      document.getElementById("ingestContent").value = tpl.content;
    });
  });

  // Export Markdown Report
  document.getElementById("exportReportBtn").addEventListener("click", () => {
    window.location.href = `/api/export?role=${encodeURIComponent(state.role)}`;
  });

  // Graph filters
  document.getElementById("graphFilters").addEventListener("change", () => {
    const checked = new Set(
      Array.from(document.querySelectorAll("#graphFilters input:checked")).map((i) => i.value)
    );
    state.mainGraph.setAllowedTypes(checked);
  });

  // Doc filter
  document.getElementById("docFilterInput").addEventListener("input", () => {
    renderDocuments(state.documents);
  });

  // Modals open/close
  document.getElementById("openIngestBtn").addEventListener("click", () => {
    document.getElementById("ingestFeedback").classList.add("hidden");
    document.getElementById("ingestModal").classList.remove("hidden");
  });
  document.getElementById("llmStatusBtn").addEventListener("click", async () => {
    const st = await api("/api/llm/status");
    document.getElementById("llmProviderSelect").value = st.configured_provider;
    document.getElementById("adaptionBaseUrlInput").value = st.adaption_base_url || "https://api.prod.adaptionlabs.ai/api/v1";
    const sel = document.getElementById("adaptionModelSelect");
    const hasOpt = Array.from(sel.options).some((o) => o.value === st.adaption_model);
    if (hasOpt) {
      sel.value = st.adaption_model;
      document.getElementById("adaptionCustomModelRow").classList.add("hidden");
    } else {
      sel.value = "__custom__";
      document.getElementById("adaptionCustomModelInput").value = st.adaption_model;
      document.getElementById("adaptionCustomModelRow").classList.remove("hidden");
    }
    document.getElementById("geminiModelInput").value = st.gemini_model;
    document.getElementById("openaiModelInput").value = st.openai_model;
    document.getElementById("llmModal").classList.remove("hidden");
  });

  document.getElementById("adaptionModelSelect").addEventListener("change", (e) => {
    document.getElementById("adaptionCustomModelRow").classList.toggle("hidden", e.target.value !== "__custom__");
  });

  document.getElementById("fetchAdaptionModelsBtn").addEventListener("click", async () => {
    const key = document.getElementById("adaptionKeyInput").value.trim();
    const baseUrl = document.getElementById("adaptionBaseUrlInput").value.trim();
    if (key) {
      await api("/api/llm/configure", {
        method: "POST",
        body: JSON.stringify({
          provider: document.getElementById("llmProviderSelect").value,
          adaption_api_key: key,
          adaption_base_url: baseUrl || "https://api.prod.adaptionlabs.ai/api/v1",
        }),
      });
    }
    const res = await api("/api/llm/adaption/models");
    const sel = document.getElementById("adaptionModelSelect");
    const current = sel.value;
    sel.innerHTML =
      res.models.map((m) => `<option value="${escapeHtml(m.id)}">${escapeHtml(m.label)}</option>`).join("") +
      `<option value="__custom__">Custom model or stack:slug...</option>`;
    if (Array.from(sel.options).some((o) => o.value === current)) sel.value = current;
    showToast(`Loaded ${res.models.length} Adaption models (${res.source}).`);
  });
  document.querySelectorAll("[data-close]").forEach((el) => {
    el.addEventListener("click", () => {
      document.getElementById(el.dataset.close).classList.add("hidden");
    });
  });

  // File upload helper
  document.getElementById("ingestFileInput").addEventListener("change", (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      document.getElementById("ingestContent").value = String(reader.result || "");
      if (!document.getElementById("ingestTitle").value) {
        document.getElementById("ingestTitle").value = file.name.replace(/\.[^.]+$/, "");
      }
    };
    reader.readAsText(file);
  });

  // Ingest submit
  document.getElementById("ingestForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const participants = document
      .getElementById("ingestParticipants")
      .value.split(",")
      .map((s) => s.trim())
      .filter(Boolean);

    const payload = {
      title: document.getElementById("ingestTitle").value.trim(),
      source_type: document.getElementById("ingestType").value,
      team: document.getElementById("ingestTeam").value,
      sensitivity: document.getElementById("ingestSensitivity").value,
      author: document.getElementById("ingestAuthor").value.trim(),
      participants,
      timestamp: document.getElementById("ingestDate").value,
      content: document.getElementById("ingestContent").value.trim(),
      tags: [],
    };

    const res = await api("/api/documents", { method: "POST", body: JSON.stringify(payload) });
    const fb = document.getElementById("ingestFeedback");
    fb.classList.remove("hidden");
    fb.innerHTML = `
      <strong>Ingested ${escapeHtml(res.document.id)}: ${escapeHtml(res.document.title)}</strong>
      <div class="small mt-12">
        • Entities: ${escapeHtml([...res.entities_extracted.projects, ...res.entities_extracted.technologies].join(", ") || "None")}<br/>
        • Claims: ${res.claims_extracted.length} | Decision: ${res.decision_extracted ? "Yes" : "No"} | Action Items: ${(res.actions_extracted || []).length}<br/>
        • Memory evolutions triggered: ${res.evolution_events.length} | New conflicts detected: ${res.conflicts_detected.length}
      </div>
    `;
    showToast(`Ingested ${res.document.id} into Organizational Memory`);
    await refreshAll();
  });

  // LLM config submit
  document.getElementById("llmForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const selModel = document.getElementById("adaptionModelSelect").value;
    const adaptionModel =
      selModel === "__custom__"
        ? document.getElementById("adaptionCustomModelInput").value.trim() || "deepseek-v4-flash"
        : selModel;
    const payload = {
      provider: document.getElementById("llmProviderSelect").value,
      adaption_api_key: document.getElementById("adaptionKeyInput").value || null,
      adaption_model: adaptionModel,
      adaption_base_url: document.getElementById("adaptionBaseUrlInput").value.trim() || "https://api.prod.adaptionlabs.ai/api/v1",
      gemini_api_key: document.getElementById("geminiKeyInput").value || null,
      openai_api_key: document.getElementById("openaiKeyInput").value || null,
      gemini_model: document.getElementById("geminiModelInput").value.trim() || "gemini-2.5-flash",
      openai_model: document.getElementById("openaiModelInput").value.trim() || "gpt-4o-mini",
    };
    const st = await api("/api/llm/configure", { method: "POST", body: JSON.stringify(payload) });
    updateLLMStatusUI(st);
    document.getElementById("llmModal").classList.add("hidden");
    showToast(`AI Engine configured: ${st.active_provider}`);
  });

  document.getElementById("testLlmBtn").addEventListener("click", async () => {
    const resBox = document.getElementById("llmTestResult");
    resBox.classList.remove("hidden");
    resBox.textContent = "Probing active AI provider...";
    const selModel = document.getElementById("adaptionModelSelect").value;
    const adaptionModel =
      selModel === "__custom__"
        ? document.getElementById("adaptionCustomModelInput").value.trim() || "deepseek-v4-flash"
        : selModel;
    await api("/api/llm/configure", {
      method: "POST",
      body: JSON.stringify({
        provider: document.getElementById("llmProviderSelect").value,
        adaption_api_key: document.getElementById("adaptionKeyInput").value || null,
        adaption_model: adaptionModel,
        adaption_base_url: document.getElementById("adaptionBaseUrlInput").value.trim() || "https://api.prod.adaptionlabs.ai/api/v1",
        gemini_api_key: document.getElementById("geminiKeyInput").value || null,
        openai_api_key: document.getElementById("openaiKeyInput").value || null,
        gemini_model: document.getElementById("geminiModelInput").value.trim() || "gemini-2.5-flash",
        openai_model: document.getElementById("openaiModelInput").value.trim() || "gpt-4o-mini",
      }),
    });
    const probe = await api("/api/llm/test", { method: "POST" });
    resBox.style.borderColor = probe.ok ? "rgba(16,185,129,0.6)" : "rgba(244,63,94,0.6)";
    resBox.textContent = `${probe.ok ? "✅" : "⚠️"} ${probe.provider} (${probe.latency_ms}ms): ${probe.message}`;
    updateLLMStatusUI(await api("/api/llm/status"));
  });

  // Reset demo
  document.getElementById("resetDemoBtn").addEventListener("click", async () => {
    await api("/api/reset", { method: "POST" });
    await refreshAll();
    document.getElementById("queryResults").classList.add("hidden");
    showToast("Reset to pre-seeded 14-document organizational dataset.");
  });

  initKnowledgeLibrary();
}

/* --- Knowledge Library + Document Processing + Adaption AI Doc Chat --- */
const SUPPORTED_EXTS = new Set(["pdf", "docx", "doc", "txt", "md", "pptx", "xlsx", "csv"]);

function formatBytes(bytes) {
  const b = Number(bytes || 0);
  if (b < 1024) return `${b} B`;
  if (b < 1024 * 1024) return `${(b / 1024).toFixed(1)} KB`;
  return `${(b / (1024 * 1024)).toFixed(2)} MB`;
}

async function loadLibrary() {
  const search = document.getElementById("libSearchInput")?.value.trim() || "";
  const category = document.getElementById("libFilterCategory")?.value || "all";
  const fileType = document.getElementById("libFilterType")?.value || "all";
  const status = document.getElementById("libFilterStatus")?.value || "all";
  const sortBy = document.getElementById("libSortSelect")?.value || "upload_desc";

  const [ovData, docsData] = await Promise.all([
    api(`/api/library/overview?role=${encodeURIComponent(state.role)}`),
    api(
      `/api/library/documents?role=${encodeURIComponent(state.role)}&search=${encodeURIComponent(search)}&category=${encodeURIComponent(category)}&file_type=${encodeURIComponent(fileType)}&status=${encodeURIComponent(status)}&sort_by=${encodeURIComponent(sortBy)}`
    ),
  ]);

  state.libraryCategories = ovData.categories || [];
  state.libraryMaxBytes = ovData.max_upload_bytes || 25 * 1024 * 1024;
  state.libraryDocs = docsData.documents || [];

  document.getElementById("libUserScopeBadge").textContent = `Owner Scope: ${ovData.user_id}`;
  renderLibraryOverview(docsData.overview || ovData.overview);
  renderLibraryCategories();
  renderLibraryDocs();
  renderDocChatSelect();
}

function renderLibraryOverview(ov) {
  if (!ov) return;
  document.getElementById("libKpiTotal").textContent = ov.total_documents;
  document.getElementById("libKpiStorage").textContent = formatBytes(ov.total_storage_bytes);
  document.getElementById("libKpiIndexed").textContent = ov.indexed_documents;
  document.getElementById("libKpiProcessing").textContent = ov.processing_documents;
  document.getElementById("libKpiFailed").textContent = ov.failed_documents;
  document.getElementById("libraryTabBadge").textContent = ov.indexed_documents;
}

function renderLibraryCategories() {
  const cats = state.libraryCategories;
  const uploadSel = document.getElementById("libUploadCategory");
  const filterSel = document.getElementById("libFilterCategory");
  const detailSel = document.getElementById("detailEditCategory");

  const prevUpload = uploadSel.value || "Projects";
  const prevFilter = filterSel.value || "all";

  const optionsHtml = cats.map((c) => `<option value="${escapeHtml(c.name)}">${escapeHtml(c.name)}</option>`).join("");
  uploadSel.innerHTML = optionsHtml;
  detailSel.innerHTML = optionsHtml;
  filterSel.innerHTML = `<option value="all">All Categories</option>` + optionsHtml;

  if (cats.some((c) => c.name === prevUpload)) uploadSel.value = prevUpload;
  filterSel.value = prevFilter;
}

function renderDocChatSelect() {
  const sel = document.getElementById("libDocChatSelect");
  const indexedDocs = state.libraryDocs.filter((d) => d.processing_status === "indexed");
  const prev = sel.value;
  sel.innerHTML = indexedDocs.length
    ? indexedDocs.map((d) => `<option value="${escapeHtml(d.id)}">[${escapeHtml(d.file_type.toUpperCase())}] ${escapeHtml(d.display_title)}</option>`).join("")
    : `<option value="">No indexed documents available yet</option>`;
  if (prev && indexedDocs.some((d) => d.id === prev)) sel.value = prev;
}

function renderLibraryDocs() {
  const container = document.getElementById("libraryDocsContainer");
  container.className = state.libraryView === "list" ? "lib-docs-list" : "lib-docs-grid";

  if (!state.libraryDocs.length) {
    container.innerHTML = `
      <div class="lib-doc-card" style="grid-column:1/-1;text-align:center;padding:28px;">
        <div style="font-size:28px;">📚</div>
        <strong style="color:#4c1d95;">No documents in your Knowledge Library yet</strong>
        <div class="lib-doc-meta">Drag &amp; drop PDF, DOCX, DOC, PPTX, XLSX, CSV, TXT, or MD files above to extract, index, and chat with Adaption AI.</div>
      </div>`;
    return;
  }

  container.innerHTML = state.libraryDocs
    .map((d) => {
      const statusCls = d.processing_status === "indexed" ? "indexed" : d.processing_status === "failed" ? "failed" : "processing";
      const statusLabel = d.ocr_required && d.processing_status === "failed" ? "OCR REQUIRED" : d.processing_status.toUpperCase();
      return `
      <div class="lib-doc-card">
        <div class="lib-doc-head">
          <div class="lib-file-icon ${escapeHtml(d.file_type)}">${escapeHtml(d.file_type.toUpperCase())}</div>
          <div style="min-width:0;flex:1;">
            <div class="lib-doc-title">${escapeHtml(d.display_title)}</div>
            <div class="lib-doc-meta">${escapeHtml(d.original_filename)} • ${formatBytes(d.file_size)}</div>
            <div class="lib-doc-meta">${escapeHtml(d.upload_date.slice(0, 10))} • ${d.page_count} pg • ${d.chunk_count} chunks</div>
          </div>
        </div>
        ${d.description ? `<div class="lib-doc-meta">${escapeHtml(d.description)}</div>` : ""}
        ${d.error_message ? `<div class="lib-error-box" style="margin:0;padding:6px 8px;font-size:11.5px;">${escapeHtml(d.error_message)}</div>` : ""}
        <div style="display:flex;gap:5px;flex-wrap:wrap;align-items:center;">
          <span class="lib-badge">${escapeHtml(d.category)}</span>
          <span class="lib-badge ${statusCls}">${escapeHtml(statusLabel)}</span>
          <span class="lib-badge">${escapeHtml(d.visibility)}</span>
          ${(d.tags || []).slice(0, 3).map((t) => `<span class="lib-badge">#${escapeHtml(t)}</span>`).join("")}
        </div>
        <div class="lib-doc-actions">
          <button type="button" class="lib-ghost-btn" onclick="openDocDetail('${escapeHtml(d.id)}')">Preview / Edit</button>
          ${d.processing_status === "indexed" ? `<button type="button" class="lib-primary-btn" onclick="askAboutSingleDoc('${escapeHtml(d.id)}')">Ask AI</button>` : ""}
          <button type="button" class="lib-ghost-btn" onclick="downloadLibraryDoc('${escapeHtml(d.id)}')">⬇</button>
          ${d.processing_status === "failed" ? `<button type="button" class="lib-ghost-btn" onclick="retryLibraryDoc('${escapeHtml(d.id)}')">↻ Retry</button>` : ""}
          <button type="button" class="lib-danger-btn" onclick="deleteLibraryDoc('${escapeHtml(d.id)}', '${escapeHtml(d.display_title)}')">✕</button>
        </div>
      </div>`;
    })
    .join("");
}

function renderUploadQueue() {
  const el = document.getElementById("uploadQueueList");
  if (!state.uploadQueue.length) {
    el.classList.add("hidden");
    el.innerHTML = "";
    return;
  }
  el.classList.remove("hidden");
  el.innerHTML = state.uploadQueue
    .map(
      (item) => `
    <div class="lib-queue-item">
      <div class="lib-queue-top">
        <div>
          <strong style="color:#1e1b4b;">${escapeHtml(item.file.name)}</strong>
          <span class="lib-doc-meta">(${formatBytes(item.file.size)})</span>
        </div>
        <div style="display:flex;gap:6px;align-items:center;">
          <span class="lib-badge ${item.status === "indexed" ? "indexed" : item.status === "failed" ? "failed" : "processing"}">${escapeHtml(item.stageLabel)}</span>
          ${item.canCancel ? `<button type="button" class="lib-danger-btn" style="padding:3px 8px;font-size:11px;" onclick="cancelQueuedUpload('${escapeHtml(item.qid)}')">Cancel</button>` : ""}
          ${item.canRetry ? `<button type="button" class="lib-ghost-btn" style="padding:3px 8px;font-size:11px;" onclick="retryQueuedUpload('${escapeHtml(item.qid)}', false)">Retry</button>` : ""}
          ${item.isDuplicate ? `<button type="button" class="lib-primary-btn" style="padding:3px 8px;font-size:11px;" onclick="retryQueuedUpload('${escapeHtml(item.qid)}', true)">Upload Copy</button>` : ""}
        </div>
      </div>
      <div class="lib-progress-bar"><div class="lib-progress-fill" style="width:${item.progress}%"></div></div>
      ${item.error ? `<div class="lib-error-box" style="margin-top:6px;padding:6px 8px;font-size:11.5px;">${escapeHtml(item.error)}</div>` : ""}
    </div>`
    )
    .join("");
}

function queueFilesUpload(fileList) {
  const files = Array.from(fileList || []);
  for (const file of files) {
    const ext = (file.name.split(".").pop() || "").toLowerCase();
    const qid = `Q-${Math.random().toString(36).slice(2, 9)}`;
    const entry = {
      qid,
      file,
      progress: 0,
      status: "uploading",
      stageLabel: "Validating...",
      error: "",
      canCancel: false,
      canRetry: false,
      isDuplicate: false,
      xhr: null,
    };
    state.uploadQueue.unshift(entry);

    if (!SUPPORTED_EXTS.has(ext)) {
      entry.status = "failed";
      entry.stageLabel = "Rejected";
      entry.error = `Unsupported file type '.${ext}'. Allowed: PDF, DOCX, DOC, PPTX, XLSX, CSV, TXT, MD.`;
      continue;
    }
    if (file.size === 0 || file.size > state.libraryMaxBytes) {
      entry.status = "failed";
      entry.stageLabel = "Rejected";
      entry.error =
        file.size === 0
          ? "File is empty (0 bytes)."
          : `File exceeds max limit (${formatBytes(state.libraryMaxBytes)}).`;
      continue;
    }
    startXhrUpload(entry, false);
  }
  renderUploadQueue();
}

function startXhrUpload(entry, allowDuplicate) {
  const form = new FormData();
  form.append("files", entry.file);
  form.append("role", state.role);
  form.append("category", document.getElementById("libUploadCategory").value || "Other");
  form.append("tags", document.getElementById("libUploadTags").value || "");
  form.append("description", document.getElementById("libUploadDesc").value || "");
  form.append("visibility", document.getElementById("libUploadVisibility").value || "private");
  form.append("allow_duplicate", allowDuplicate ? "true" : "false");

  const xhr = new XMLHttpRequest();
  entry.xhr = xhr;
  entry.status = "uploading";
  entry.stageLabel = "Uploading 0%";
  entry.error = "";
  entry.canCancel = true;
  entry.canRetry = false;
  entry.isDuplicate = false;

  xhr.upload.onprogress = (evt) => {
    if (evt.lengthComputable) {
      const pct = Math.round((evt.loaded / evt.total) * 75);
      entry.progress = pct;
      entry.stageLabel = pct >= 75 ? "Extracting & Indexing..." : `Uploading ${Math.round((evt.loaded / evt.total) * 100)}%`;
      renderUploadQueue();
    }
  };

  xhr.onload = async () => {
    entry.canCancel = false;
    entry.xhr = null;
    let data = {};
    try {
      data = JSON.parse(xhr.responseText || "{}");
    } catch {
      data = {};
    }

    if (xhr.status >= 200 && xhr.status < 300) {
      const doc = data.uploaded?.[0] || data;
      if (doc.processing_status === "indexed") {
        entry.progress = 100;
        entry.status = "indexed";
        entry.stageLabel = `Indexed (${doc.chunk_count} chunks)`;
        showToast(`Uploaded & indexed: ${doc.display_title}`);
      } else {
        entry.progress = 100;
        entry.status = "failed";
        entry.stageLabel = doc.ocr_required ? "OCR Required" : "Extraction Failed";
        entry.error = doc.error_message || "Document processing failed.";
      }
      await loadLibrary();
    } else if (xhr.status === 409) {
      entry.progress = 100;
      entry.status = "failed";
      entry.stageLabel = "Duplicate";
      entry.isDuplicate = true;
      entry.error = data.detail || "Duplicate file already exists in your library.";
    } else {
      entry.status = "failed";
      entry.stageLabel = "Failed";
      entry.canRetry = true;
      entry.error = data.detail || `Upload failed (HTTP ${xhr.status}).`;
    }
    renderUploadQueue();
  };

  xhr.onerror = () => {
    entry.canCancel = false;
    entry.canRetry = true;
    entry.status = "failed";
    entry.stageLabel = "Network Error";
    entry.error = "Network failure during upload.";
    renderUploadQueue();
  };

  xhr.onabort = () => {
    entry.canCancel = false;
    entry.canRetry = true;
    entry.status = "failed";
    entry.stageLabel = "Cancelled";
    entry.error = "Upload cancelled by user.";
    renderUploadQueue();
  };

  xhr.open("POST", "/api/library/upload");
  if (state.customUserId) {
    xhr.setRequestHeader("X-Echo-User", state.customUserId);
  }
  xhr.send(form);
}

window.cancelQueuedUpload = function (qid) {
  const item = state.uploadQueue.find((q) => q.qid === qid);
  if (item?.xhr) item.xhr.abort();
};

window.retryQueuedUpload = function (qid, allowDuplicate) {
  const item = state.uploadQueue.find((q) => q.qid === qid);
  if (item) {
    startXhrUpload(item, allowDuplicate);
    renderUploadQueue();
  }
};

window.openDocDetail = async function (docId) {
  const detail = await api(`/api/library/documents/${encodeURIComponent(docId)}?role=${encodeURIComponent(state.role)}`);
  const d = detail.document;
  document.getElementById("detailDocId").value = d.id;
  document.getElementById("detailModalHeading").textContent = d.display_title;
  document.getElementById("detailModalSub").textContent = `${d.id} • ${d.original_filename} • ${formatBytes(d.file_size)} • Uploaded ${d.upload_date.slice(0, 19).replace("T", " ")}`;
  document.getElementById("detailEditTitle").value = d.display_title;
  document.getElementById("detailEditCategory").value = d.category;
  document.getElementById("detailEditTags").value = (d.tags || []).join(", ");
  document.getElementById("detailEditVisibility").value = d.visibility || "private";
  document.getElementById("detailEditDesc").value = d.description || "";

  document.getElementById("detailStatsBar").innerHTML = `
    <span class="lib-badge">${escapeHtml(d.file_type.toUpperCase())}</span>
    <span class="lib-badge ${d.processing_status === "indexed" ? "indexed" : "failed"}">Status: ${escapeHtml(d.processing_status)}</span>
    <span class="lib-badge">Extraction: ${escapeHtml(d.extraction_status)}</span>
    <span class="lib-badge">Indexing: ${escapeHtml(d.indexing_status)}</span>
    <span class="lib-badge">Pages/Sections: ${d.page_count}</span>
    <span class="lib-badge">Chunks: ${d.chunk_count}</span>
    <span class="lib-badge">Words: ${d.word_count}</span>
  `;

  document.getElementById("detailTextPreview").textContent =
    d.preview_text || d.error_message || "No extracted text preview available.";

  const pdfBtn = document.getElementById("detailTabPdfBtn");
  const pdfFrame = document.getElementById("detailPdfFrame");
  if (state.previewBlobUrl) {
    URL.revokeObjectURL(state.previewBlobUrl);
    state.previewBlobUrl = null;
  }
  if (d.file_type === "pdf") {
    pdfBtn.classList.remove("hidden");
    const previewUrl = `/api/library/documents/${encodeURIComponent(d.id)}/preview?role=${encodeURIComponent(state.role)}`;
    if (state.customUserId) {
      pdfFrame.src = "about:blank";
      fetch(previewUrl, { headers: getTraceHeaders() })
        .then((res) => (res.ok ? res.blob() : Promise.reject(new Error(`HTTP ${res.status}`))))
        .then((blob) => {
          state.previewBlobUrl = URL.createObjectURL(blob);
          pdfFrame.src = state.previewBlobUrl;
        })
        .catch(() => {
          pdfFrame.src = "about:blank";
        });
    } else {
      pdfFrame.src = previewUrl;
    }
  } else {
    pdfBtn.classList.add("hidden");
    pdfFrame.src = "about:blank";
  }

  document.getElementById("detailJobsList").innerHTML = (detail.jobs || [])
    .map(
      (j) => `<div class="lib-queue-item">
        <div class="lib-queue-top">
          <strong>${escapeHtml(j.stage.toUpperCase())}</strong>
          <span class="lib-badge ${j.status === "completed" ? "indexed" : j.status === "failed" ? "failed" : "processing"}">${escapeHtml(j.status)} (${j.progress_pct}%)</span>
        </div>
        <div class="lib-doc-meta">${escapeHtml(j.detail)} • ${escapeHtml(j.updated_at.slice(0, 19).replace("T", " "))}</div>
      </div>`
    )
    .join("");

  // Reset tab view to Extracted Text
  document.getElementById("detailTextPreview").classList.remove("hidden");
  document.getElementById("detailPdfFrame").classList.add("hidden");
  document.getElementById("detailJobsList").classList.add("hidden");
  document.getElementById("detailTabTextBtn").classList.add("active");
  document.getElementById("detailTabPdfBtn").classList.remove("active");
  document.getElementById("detailTabJobsBtn").classList.remove("active");

  document.getElementById("docDetailModal").classList.remove("hidden");
};

window.downloadLibraryDoc = async function (docId) {
  const url = `/api/library/documents/${encodeURIComponent(docId)}/download?role=${encodeURIComponent(state.role)}`;
  if (!state.customUserId) {
    window.location.href = url;
    return;
  }
  const res = await fetch(url, { headers: getTraceHeaders() });
  if (!res.ok) {
    showToast(`Download blocked (HTTP ${res.status})`);
    return;
  }
  const blob = await res.blob();
  const disp = res.headers.get("Content-Disposition") || "";
  const match = disp.match(/filename\*?=(?:UTF-8'')?["']?([^"';]+)/i);
  const filename = match ? decodeURIComponent(match[1]) : `trace-doc-${docId}`;
  const blobUrl = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = blobUrl;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(blobUrl), 1500);
};

window.retryLibraryDoc = async function (docId) {
  const res = await api(`/api/library/documents/${encodeURIComponent(docId)}/retry?role=${encodeURIComponent(state.role)}`, {
    method: "POST",
  });
  showToast(`Retried processing: ${res.document.processing_status}`);
  await loadLibrary();
};

window.deleteLibraryDoc = async function (docId, title) {
  if (!window.confirm(`Permanently delete "${title}" and all its indexed chunks?`)) return;
  await api(`/api/library/documents/${encodeURIComponent(docId)}?role=${encodeURIComponent(state.role)}`, {
    method: "DELETE",
  });
  document.getElementById("docDetailModal").classList.add("hidden");
  showToast(`Deleted document "${title}".`);
  await loadLibrary();
};

window.askAboutSingleDoc = function (docId) {
  document.getElementById("docDetailModal").classList.add("hidden");
  document.querySelector('input[name="libChatMode"][value="single"]').checked = true;
  document.getElementById("libDocChatSelect").classList.remove("hidden");
  document.getElementById("libDocChatSelect").value = docId;
  const optText = document.getElementById("libDocChatSelect").selectedOptions[0]?.textContent || "Selected Document";
  document.getElementById("libDocChatModeBadge").textContent = optText;
  document.getElementById("libDocChatInput").focus();
};

async function runDocAiChat(question) {
  const mode = document.querySelector('input[name="libChatMode"]:checked')?.value || "all";
  const docId = mode === "single" ? document.getElementById("libDocChatSelect").value : null;
  const loadEl = document.getElementById("libDocChatLoading");
  const errEl = document.getElementById("libDocChatError");
  const ansBox = document.getElementById("libDocChatAnswerBox");
  const btn = document.getElementById("libDocChatBtn");

  errEl.classList.add("hidden");
  loadEl.classList.remove("hidden");
  btn.disabled = true;

  try {
    const res = await api("/api/library/chat", {
      method: "POST",
      body: JSON.stringify({
        question,
        document_id: docId || null,
        conversation_id: state.docChatConversationId,
        role: state.role,
      }),
    });
    state.docChatConversationId = res.conversation_id;
    ansBox.classList.remove("hidden");
    document.getElementById("libDocChatMeta").textContent = `Model: ${res.model} • Mode: ${res.mode} • ⏱ ${res.response_time_ms}ms`;
    document.getElementById("libDocChatAnswerBody").innerHTML = renderMarkdown(res.answer);

    const citesEl = document.getElementById("libDocChatCitations");
    citesEl.innerHTML = (res.citations || []).length
      ? res.citations
          .map(
            (c) => `
          <div class="lib-citation-card">
            <div style="display:flex;justify-content:space-between;gap:8px;align-items:center;flex-wrap:wrap;">
              <strong>${escapeHtml(c.document_title)} ${c.page_number ? `(Page/Slide ${c.page_number})` : ""}</strong>
              <button type="button" class="lib-ghost-btn" style="padding:2px 8px;font-size:11px;" onclick="openDocDetail('${escapeHtml(c.document_id)}')">Open Source Document</button>
            </div>
            <div class="lib-doc-meta" style="margin-top:3px;">${escapeHtml(c.section_label || c.original_filename)}</div>
            <div style="margin-top:5px;color:#334155;">${escapeHtml(c.excerpt)}</div>
          </div>`
          )
          .join("")
      : `<div class="lib-doc-meta">No document passages cited.</div>`;
  } catch (err) {
    let msg = err.message;
    try {
      const parsed = JSON.parse(msg);
      msg = parsed.detail || msg;
    } catch {}
    errEl.textContent = msg;
    errEl.classList.remove("hidden");
  } finally {
    loadEl.classList.add("hidden");
    btn.disabled = false;
  }
}

function initKnowledgeLibrary() {
  // Quick jump button + Theme toggle
  document.getElementById("openLibraryBtn").addEventListener("click", () => {
    document.querySelector('.tab[data-tab="library"]').click();
  });

  document.getElementById("themeToggleBtn").addEventListener("click", (e) => {
    const isDark = document.body.classList.toggle("dark-velvet");
    e.target.textContent = isDark ? "☀ Royal Lavender" : "🌙 Dark Velvet";
  });

  // Dropzone & Browse Files
  const dz = document.getElementById("libDropzone");
  const fileIn = document.getElementById("libFileInput");
  document.getElementById("libBrowseBtn").addEventListener("click", (e) => {
    e.stopPropagation();
    fileIn.click();
  });
  dz.addEventListener("click", () => fileIn.click());
  dz.addEventListener("dragover", (e) => {
    e.preventDefault();
    dz.classList.add("dragover");
  });
  dz.addEventListener("dragleave", () => dz.classList.remove("dragover"));
  dz.addEventListener("drop", (e) => {
    e.preventDefault();
    dz.classList.remove("dragover");
    if (e.dataTransfer?.files?.length) queueFilesUpload(e.dataTransfer.files);
  });
  fileIn.addEventListener("change", () => {
    if (fileIn.files?.length) {
      queueFilesUpload(fileIn.files);
      fileIn.value = "";
    }
  });

  // Custom Category
  document.getElementById("libAddCatBtn").addEventListener("click", () => {
    document.getElementById("libCustomCatRow").classList.remove("hidden");
    document.getElementById("libNewCatInput").focus();
  });
  document.getElementById("libCancelCatBtn").addEventListener("click", () => {
    document.getElementById("libCustomCatRow").classList.add("hidden");
  });
  document.getElementById("libSaveCatBtn").addEventListener("click", async () => {
    const name = document.getElementById("libNewCatInput").value.trim();
    if (!name) return;
    await api("/api/library/categories", {
      method: "POST",
      body: JSON.stringify({ name, role: state.role }),
    });
    document.getElementById("libNewCatInput").value = "";
    document.getElementById("libCustomCatRow").classList.add("hidden");
    await loadLibrary();
    document.getElementById("libUploadCategory").value = name;
    showToast(`Created category "${name}".`);
  });

  // Search, Filters, Sort & Grid/List View
  ["libSearchInput", "libFilterCategory", "libFilterType", "libFilterStatus", "libSortSelect"].forEach((id) => {
    document.getElementById(id).addEventListener(id === "libSearchInput" ? "input" : "change", () => {
      loadLibrary();
    });
  });

  document.getElementById("libGridViewBtn").addEventListener("click", () => {
    state.libraryView = "grid";
    document.getElementById("libGridViewBtn").classList.add("active");
    document.getElementById("libListViewBtn").classList.remove("active");
    renderLibraryDocs();
  });
  document.getElementById("libListViewBtn").addEventListener("click", () => {
    state.libraryView = "list";
    document.getElementById("libListViewBtn").classList.add("active");
    document.getElementById("libGridViewBtn").classList.remove("active");
    renderLibraryDocs();
  });

  // Document Detail Edit / Actions / Preview tabs
  document.getElementById("docEditForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const docId = document.getElementById("detailDocId").value;
    const tags = document
      .getElementById("detailEditTags")
      .value.split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    await api(`/api/library/documents/${encodeURIComponent(docId)}`, {
      method: "PATCH",
      body: JSON.stringify({
        display_title: document.getElementById("detailEditTitle").value.trim(),
        category: document.getElementById("detailEditCategory").value,
        visibility: document.getElementById("detailEditVisibility").value,
        description: document.getElementById("detailEditDesc").value.trim(),
        tags,
        role: state.role,
      }),
    });
    showToast("Saved document metadata.");
    await loadLibrary();
    await openDocDetail(docId);
  });

  document.getElementById("detailAskAiBtn").addEventListener("click", () => {
    askAboutSingleDoc(document.getElementById("detailDocId").value);
  });
  document.getElementById("detailDownloadBtn").addEventListener("click", () => {
    downloadLibraryDoc(document.getElementById("detailDocId").value);
  });
  document.getElementById("detailRetryBtn").addEventListener("click", async () => {
    const id = document.getElementById("detailDocId").value;
    await retryLibraryDoc(id);
    await openDocDetail(id);
  });
  document.getElementById("detailDeleteBtn").addEventListener("click", () => {
    deleteLibraryDoc(
      document.getElementById("detailDocId").value,
      document.getElementById("detailEditTitle").value
    );
  });

  document.getElementById("detailTabTextBtn").addEventListener("click", () => {
    document.getElementById("detailTextPreview").classList.remove("hidden");
    document.getElementById("detailPdfFrame").classList.add("hidden");
    document.getElementById("detailJobsList").classList.add("hidden");
    document.getElementById("detailTabTextBtn").classList.add("active");
    document.getElementById("detailTabPdfBtn").classList.remove("active");
    document.getElementById("detailTabJobsBtn").classList.remove("active");
  });
  document.getElementById("detailTabPdfBtn").addEventListener("click", () => {
    document.getElementById("detailTextPreview").classList.add("hidden");
    document.getElementById("detailPdfFrame").classList.remove("hidden");
    document.getElementById("detailJobsList").classList.add("hidden");
    document.getElementById("detailTabTextBtn").classList.remove("active");
    document.getElementById("detailTabPdfBtn").classList.add("active");
    document.getElementById("detailTabJobsBtn").classList.remove("active");
  });
  document.getElementById("detailTabJobsBtn").addEventListener("click", () => {
    document.getElementById("detailTextPreview").classList.add("hidden");
    document.getElementById("detailPdfFrame").classList.add("hidden");
    document.getElementById("detailJobsList").classList.remove("hidden");
    document.getElementById("detailTabTextBtn").classList.remove("active");
    document.getElementById("detailTabPdfBtn").classList.remove("active");
    document.getElementById("detailTabJobsBtn").classList.add("active");
  });

  // Document AI Chat
  document.querySelectorAll('input[name="libChatMode"]').forEach((r) => {
    r.addEventListener("change", () => {
      const isSingle = document.querySelector('input[name="libChatMode"]:checked').value === "single";
      document.getElementById("libDocChatSelect").classList.toggle("hidden", !isSingle);
      document.getElementById("libDocChatModeBadge").textContent = isSingle
        ? document.getElementById("libDocChatSelect").selectedOptions[0]?.textContent || "Specific Document"
        : "All My Documents";
    });
  });

  document.getElementById("libDocChatSelect").addEventListener("change", (e) => {
    if (document.querySelector('input[name="libChatMode"]:checked').value === "single") {
      document.getElementById("libDocChatModeBadge").textContent =
        e.target.selectedOptions[0]?.textContent || "Specific Document";
    }
  });

  document.querySelectorAll(".lib-chip[data-docq]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const q = btn.dataset.docq;
      document.getElementById("libDocChatInput").value = q;
      runDocAiChat(q);
    });
  });

  document.getElementById("libDocChatForm").addEventListener("submit", (e) => {
    e.preventDefault();
    const q = document.getElementById("libDocChatInput").value.trim();
    if (q) runDocAiChat(q);
  });
}

init().catch((err) => {
  console.error(err);
  showToast(`Error initializing UI: ${err.message}`);
});
