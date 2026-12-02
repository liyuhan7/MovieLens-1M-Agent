import { esc } from "./constants.js";

/* Typed node aesthetics for the deep-slate drafting stage */
const NODE_STYLES = {
  seed:      { fill: "#ef4444", stroke: "#fca5a5", glow: "rgba(239, 68, 68, 0.35)", label: "核心种子", shape: "circle" },
  user:      { fill: "#f59e0b", stroke: "#fde68a", glow: "rgba(245, 158, 11, 0.32)", label: "目标用户", shape: "circle" },
  candidate: { fill: "#10b981", stroke: "#a7f3d0", glow: "rgba(16, 185, 129, 0.32)", label: "推荐电影", shape: "diamond" },
  ranked:    { fill: "#10b981", stroke: "#a7f3d0", glow: "rgba(16, 185, 129, 0.32)", label: "关联节点", shape: "diamond" },
  movie:     { fill: "#38bdf8", stroke: "#bae6fd", glow: "rgba(56, 189, 248, 0.25)", label: "电影节点", shape: "circle" },
  history:   { fill: "#60a5fa", stroke: "#bfdbfe", glow: "rgba(96, 165, 250, 0.25)", label: "历史高分电影", shape: "circle" },
  genre:     { fill: "#a78bfa", stroke: "#ddd6fe", glow: "rgba(167, 139, 250, 0.28)", label: "电影类型", shape: "hex" },
  witness:   { fill: "#fb923c", stroke: "#fed7aa", glow: "rgba(251, 146, 60, 0.26)", label: "共同高分用户", shape: "circle" },
};

const EDGE_COLORS = {
  RATED:      "rgba(245, 158, 11, 0.55)",
  IN_GENRE:   "rgba(167, 139, 250, 0.45)",
  SIMILARITY: "rgba(148, 163, 184, 0.42)",
  CO_RATED:   "rgba(16, 185, 129, 0.55)",
  PROPAGATE:  "rgba(56, 189, 248, 0.52)",
};

function drawHex(ctx, x, y, r) {
  ctx.beginPath();
  for (let i = 0; i < 6; i++) {
    const a = (Math.PI / 3) * i - Math.PI / 6;
    const px = x + r * Math.cos(a);
    const py = y + r * Math.sin(a);
    if (i === 0) ctx.moveTo(px, py);
    else ctx.lineTo(px, py);
  }
  ctx.closePath();
}

function drawDiamond(ctx, x, y, r) {
  ctx.beginPath();
  ctx.moveTo(x, y - r * 1.18);
  ctx.lineTo(x + r * 1.18, y);
  ctx.lineTo(x, y + r * 1.18);
  ctx.lineTo(x - r * 1.18, y);
  ctx.closePath();
}

/**
 * Mounts an interactive Canvas Force-Directed & Radial Knowledge Graph.
 *
 * @param {HTMLElement} container - Container hosting toolbar, viewport, canvas, legend, tooltip
 * @param {Object} spec - { nodes: [{id, label, type, radius?, entityKind?, entityId?, meta?, color?}], edges: [{source, target, weight?, type?, label?}], defaultLayout? }
 * @param {Object} callbacks - { onNodeClick?: (node) => void }
 */
export function mountKnowledgeGraph(container, spec, callbacks = {}) {
  if (!container) return () => {};
  const canvas = container.querySelector(".graph-canvas");
  const tooltip = container.querySelector(".graph-tooltip");
  const legendEl = container.querySelector(".graph-legend");
  if (!canvas) return () => {};

  const nodes = (spec.nodes || []).map((n, idx) => ({
    ...n,
    radius: n.radius || (n.type === "seed" || n.type === "user" ? 13 : n.type === "genre" ? 11 : 9),
    x: 0,
    y: 0,
    vx: 0,
    vy: 0,
    pinned: false,
    _idx: idx,
  }));
  const nodeMap = new Map(nodes.map((n) => [n.id, n]));
  const edges = (spec.edges || [])
    .map((e) => ({
      ...e,
      s: nodeMap.get(e.source),
      t: nodeMap.get(e.target),
      weight: typeof e.weight === "number" ? e.weight : 0.5,
      type: e.type || "SIMILARITY",
    }))
    .filter((e) => e.s && e.t && e.s !== e.t);

  const presentTypes = [...new Set(nodes.map((n) => n.type || "movie"))];
  const hiddenTypes = new Set();

  let layoutMode = spec.defaultLayout || "force"; // "force" | "radial"
  let width = 640;
  let height = 380;
  let scale = 1;
  let panX = 0;
  let panY = 0;
  let hoverNode = null;
  let dragNode = null;
  let isPanning = false;
  let panStart = { x: 0, y: 0, ox: 0, oy: 0 };
  let didDrag = false;
  let rafId = null;
  let alpha = 1;
  let destroyed = false;

  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  function initPositions() {
    const cx = width / 2;
    const cy = height / 2;
    if (layoutMode === "radial") {
      // Group by priority ring: seed/user at center, middle ring, outer ring
      const centerNodes = nodes.filter((n) => n.type === "seed" || n.type === "user");
      const midNodes = nodes.filter((n) => n.type === "history" || n.type === "genre" || n.type === "witness");
      const outerNodes = nodes.filter((n) => !centerNodes.includes(n) && !midNodes.includes(n));
      const baseR = Math.min(width, height) * 0.36;

      centerNodes.forEach((n, i) => {
        const angle = (i / Math.max(centerNodes.length, 1)) * Math.PI * 2;
        const r = centerNodes.length === 1 ? 0 : 28;
        n.x = cx + r * Math.cos(angle);
        n.y = cy + r * Math.sin(angle);
        n.vx = n.vy = 0;
      });
      if (midNodes.length) {
        const rMid = baseR * 0.56;
        midNodes.forEach((n, i) => {
          const a = (i / midNodes.length) * Math.PI * 2 - Math.PI / 2;
          n.x = cx + rMid * Math.cos(a);
          n.y = cy + rMid * Math.sin(a);
          n.vx = n.vy = 0;
        });
      }
      const rOut = midNodes.length ? baseR * 1.05 : baseR * 0.85;
      outerNodes.forEach((n, i) => {
        const a = (i / Math.max(outerNodes.length, 1)) * Math.PI * 2 - Math.PI / 2;
        n.x = cx + rOut * Math.cos(a);
        n.y = cy + rOut * Math.sin(a);
        n.vx = n.vy = 0;
      });
      alpha = 0;
    } else {
      const r = Math.min(width, height) * 0.28;
      nodes.forEach((n, i) => {
        if (n.type === "seed" || n.type === "user") {
          n.x = cx + (i % 2 === 0 ? -6 : 6);
          n.y = cy + (i % 3 === 0 ? -4 : 4);
        } else {
          const a = (i / Math.max(nodes.length, 1)) * Math.PI * 2;
          const jitter = 0.65 + ((i * 37) % 10) / 15;
          n.x = cx + r * jitter * Math.cos(a);
          n.y = cy + r * jitter * Math.sin(a);
        }
        n.vx = n.vy = 0;
      });
      alpha = 1;
      if (reducedMotion) {
        for (let k = 0; k < 120; k++) stepPhysics(0.7);
        alpha = 0;
      }
    }
  }

  function stepPhysics(stepScale = 1) {
    if (layoutMode !== "force" || nodes.length < 2) return;
    const cx = width / 2;
    const cy = height / 2;
    const repulsion = 2600 + nodes.length * 45;
    const idealLen = Math.max(72, Math.min(132, Math.min(width, height) * 0.28));
    const damping = 0.82;

    for (let i = 0; i < nodes.length; i++) {
      const a = nodes[i];
      if (hiddenTypes.has(a.type)) continue;
      for (let j = i + 1; j < nodes.length; j++) {
        const b = nodes[j];
        if (hiddenTypes.has(b.type)) continue;
        let dx = a.x - b.x;
        let dy = a.y - b.y;
        let d2 = dx * dx + dy * dy;
        if (d2 < 1) {
          dx = (Math.random() - 0.5) * 2;
          dy = (Math.random() - 0.5) * 2;
          d2 = 4;
        }
        const d = Math.sqrt(d2);
        const minDist = a.radius + b.radius + 26;
        let force = (repulsion / d2) * alpha;
        if (d < minDist) force += (minDist - d) * 0.45;
        const fx = (dx / d) * force * stepScale;
        const fy = (dy / d) * force * stepScale;
        a.vx += fx;
        a.vy += fy;
        b.vx -= fx;
        b.vy -= fy;
      }
    }

    for (const e of edges) {
      if (hiddenTypes.has(e.s.type) || hiddenTypes.has(e.t.type)) continue;
      const dx = e.t.x - e.s.x;
      const dy = e.t.y - e.s.y;
      const d = Math.max(1, Math.hypot(dx, dy));
      const targetLen = e.type === "IN_GENRE" ? idealLen * 0.86 : idealLen;
      const spring = (d - targetLen) * (0.022 + Math.min(0.03, e.weight * 0.025)) * alpha * stepScale;
      const fx = (dx / d) * spring;
      const fy = (dy / d) * spring;
      e.s.vx += fx;
      e.s.vy += fy;
      e.t.vx -= fx;
      e.t.vy -= fy;
    }

    const pad = 42;
    for (const n of nodes) {
      if (hiddenTypes.has(n.type)) continue;
      if (n === dragNode || n.pinned) {
        n.vx = 0;
        n.vy = 0;
        continue;
      }
      // Gentle center gravity (stronger for seed/user)
      const g = (n.type === "seed" || n.type === "user") ? 0.045 : 0.014;
      n.vx += (cx - n.x) * g * alpha * stepScale;
      n.vy += (cy - n.y) * g * alpha * stepScale;
      n.vx *= damping;
      n.vy *= damping;
      n.x += Math.max(-18, Math.min(18, n.vx));
      n.y += Math.max(-18, Math.min(18, n.vy));
      n.x = Math.max(pad, Math.min(width - pad, n.x));
      n.y = Math.max(pad, Math.min(height - pad, n.y));
    }

    alpha = Math.max(0.008, alpha * 0.985);
  }

  function screenToWorld(sx, sy) {
    return {
      x: (sx - panX) / scale,
      y: (sy - panY) / scale,
    };
  }

  function hitTest(sx, sy) {
    const { x, y } = screenToWorld(sx, sy);
    for (let i = nodes.length - 1; i >= 0; i--) {
      const n = nodes[i];
      if (hiddenTypes.has(n.type)) continue;
      if (Math.hypot(n.x - x, n.y - y) <= n.radius + 6 / scale) return n;
    }
    return null;
  }

  function paint() {
    if (destroyed) return;
    const ratio = window.devicePixelRatio || 1;
    const rect = canvas.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    if (Math.round(rect.width) !== width || Math.round(rect.height) !== height) {
      width = Math.round(rect.width);
      height = Math.round(rect.height);
    }
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
    const ctx = canvas.getContext("2d");
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    ctx.clearRect(0, 0, width, height);

    ctx.save();
    ctx.translate(panX, panY);
    ctx.scale(scale, scale);

    // Adjacent set when hovering
    const adjNodes = new Set();
    if (hoverNode) {
      adjNodes.add(hoverNode.id);
      for (const e of edges) {
        if (e.s.id === hoverNode.id) adjNodes.add(e.t.id);
        if (e.t.id === hoverNode.id) adjNodes.add(e.s.id);
      }
    }

    // Draw edges
    for (const e of edges) {
      if (hiddenTypes.has(e.s.type) || hiddenTypes.has(e.t.type)) continue;
      const isHot = hoverNode && (e.s.id === hoverNode.id || e.t.id === hoverNode.id);
      const isDim = hoverNode && !isHot;

      ctx.beginPath();
      ctx.moveTo(e.s.x, e.s.y);
      ctx.lineTo(e.t.x, e.t.y);
      ctx.strokeStyle = isHot
        ? "#7dd3fc"
        : isDim
          ? "rgba(100, 116, 139, 0.14)"
          : (EDGE_COLORS[e.type] || EDGE_COLORS.SIMILARITY);
      ctx.lineWidth = isHot ? 2.2 : Math.max(0.9, Math.min(2.6, 0.8 + e.weight * 2.1));
      if (e.type === "IN_GENRE") ctx.setLineDash([4, 3]);
      else ctx.setLineDash([]);
      ctx.stroke();
      ctx.setLineDash([]);

      // Directional arrow for directed semantic relations
      if ((e.type === "RATED" || e.type === "CO_RATED" || e.type === "PROPAGATE") && !isDim) {
        const angle = Math.atan2(e.t.y - e.s.y, e.t.x - e.s.x);
        const ax = e.t.x - Math.cos(angle) * (e.t.radius + 5);
        const ay = e.t.y - Math.sin(angle) * (e.t.radius + 5);
        ctx.beginPath();
        ctx.moveTo(ax, ay);
        ctx.lineTo(ax - 6 * Math.cos(angle - 0.4), ay - 6 * Math.sin(angle - 0.4));
        ctx.lineTo(ax - 6 * Math.cos(angle + 0.4), ay - 6 * Math.sin(angle + 0.4));
        ctx.closePath();
        ctx.fillStyle = isHot ? "#7dd3fc" : (EDGE_COLORS[e.type] || "#94a3b8");
        ctx.fill();
      }

      // Edge label only on hovered edges for clean legibility
      if (isHot && e.label) {
        const mx = (e.s.x + e.t.x) / 2;
        const my = (e.s.y + e.t.y) / 2;
        ctx.font = '600 11px "PingFang SC","Microsoft YaHei",sans-serif';
        const tw = ctx.measureText(e.label).width;
        ctx.fillStyle = "rgba(15, 23, 42, 0.86)";
        ctx.fillRect(mx - tw / 2 - 4, my - 8, tw + 8, 16);
        ctx.fillStyle = "#bae6fd";
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText(e.label, mx, my);
      }
    }

    // Draw nodes
    for (const n of nodes) {
      if (hiddenTypes.has(n.type)) continue;
      const st = NODE_STYLES[n.type] || NODE_STYLES.movie;
      const fill = n.color || st.fill;
      const isHot = hoverNode && hoverNode.id === n.id;
      const isAdj = !hoverNode || adjNodes.has(n.id);
      const r = isHot ? n.radius + 2.5 : n.radius;

      ctx.save();
      ctx.globalAlpha = isAdj ? 1 : 0.22;

      // Halo glow for focal/hovered nodes
      if (isHot || n.type === "seed" || n.type === "user") {
        ctx.beginPath();
        ctx.arc(n.x, n.y, r + 6, 0, Math.PI * 2);
        ctx.fillStyle = st.glow;
        ctx.fill();
      }

      if (st.shape === "hex") drawHex(ctx, n.x, n.y, r);
      else if (st.shape === "diamond") drawDiamond(ctx, n.x, n.y, r);
      else {
        ctx.beginPath();
        ctx.arc(n.x, n.y, r, 0, Math.PI * 2);
      }

      ctx.fillStyle = fill;
      ctx.fill();
      ctx.lineWidth = isHot ? 2.4 : 1.6;
      ctx.strokeStyle = isHot ? "#ffffff" : st.stroke;
      ctx.stroke();

      // Label
      const showLabel = isHot || isAdj || nodes.length <= 28;
      if (showLabel) {
        const short = n.label.length > 16 ? n.label.slice(0, 15) + "…" : n.label;
        ctx.font = `${isHot || n.type === "seed" || n.type === "user" ? "600 " : "500 "}11.5px "PingFang SC","Microsoft YaHei",sans-serif`;
        ctx.textAlign = "center";
        ctx.textBaseline = "top";
        const ly = n.y + r + 5;
        ctx.fillStyle = "rgba(15, 23, 42, 0.72)";
        const tw = ctx.measureText(short).width;
        ctx.fillRect(n.x - tw / 2 - 3, ly - 1, tw + 6, 15);
        ctx.fillStyle = isHot ? "#ffffff" : "#e2e8f0";
        ctx.fillText(short, n.x, ly);
      }
      ctx.restore();
    }

    ctx.restore();
  }

  function tick() {
    if (destroyed) return;
    if (layoutMode === "force" && alpha > 0.012) {
      stepPhysics();
      paint();
      rafId = requestAnimationFrame(tick);
    } else {
      paint();
      rafId = null;
    }
  }

  function kick(newAlpha = 0.65) {
    alpha = Math.max(alpha, newAlpha);
    if (!rafId) rafId = requestAnimationFrame(tick);
  }

  // Render interactive legend
  if (legendEl) {
    legendEl.innerHTML = presentTypes.map((type) => {
      const st = NODE_STYLES[type] || NODE_STYLES.movie;
      return `<button type="button" class="legend-toggle" data-node-type="${esc(type)}">
        <span class="legend-swatch" style="background:${st.fill}"></span>
        <span>${esc(st.label)}</span>
      </button>`;
    }).join("");
    legendEl.addEventListener("click", (evt) => {
      const btn = evt.target.closest("[data-node-type]");
      if (!btn) return;
      const t = btn.dataset.nodeType;
      if (hiddenTypes.has(t)) hiddenTypes.delete(t);
      else hiddenTypes.add(t);
      btn.classList.toggle("is-muted", hiddenTypes.has(t));
      paint();
    });
  }

  // Toolbar controls
  container.querySelectorAll("[data-graph-layout]").forEach((btn) => {
    btn.addEventListener("click", () => {
      layoutMode = btn.dataset.graphLayout;
      container.querySelectorAll("[data-graph-layout]").forEach((b) => {
        b.setAttribute("aria-selected", String(b === btn));
      });
      initPositions();
      if (layoutMode === "force") kick(1);
      else paint();
    });
  });

  const zoomBy = (factor) => {
    const cx = width / 2;
    const cy = height / 2;
    const next = Math.max(0.45, Math.min(2.8, scale * factor));
    panX = cx - ((cx - panX) / scale) * next;
    panY = cy - ((cy - panY) / scale) * next;
    scale = next;
    paint();
  };

  container.querySelector("[data-graph-action='zoom-in']")?.addEventListener("click", () => zoomBy(1.22));
  container.querySelector("[data-graph-action='zoom-out']")?.addEventListener("click", () => zoomBy(0.82));
  container.querySelector("[data-graph-action='reset']")?.addEventListener("click", () => {
    scale = 1;
    panX = 0;
    panY = 0;
    nodes.forEach((n) => { n.pinned = false; });
    initPositions();
    if (layoutMode === "force") kick(0.95);
    else paint();
  });
  container.querySelector("[data-graph-action='export']")?.addEventListener("click", () => {
    const link = document.createElement("a");
    link.download = `movielens-knowledge-graph.png`;
    link.href = canvas.toDataURL("image/png");
    link.click();
  });

  // Pointer interactions
  const onPointerDown = (evt) => {
    const rect = canvas.getBoundingClientRect();
    const sx = evt.clientX - rect.left;
    const sy = evt.clientY - rect.top;
    didDrag = false;
    const hit = hitTest(sx, sy);
    if (hit) {
      dragNode = hit;
      hit.pinned = true;
    } else {
      isPanning = true;
      panStart = { x: evt.clientX, y: evt.clientY, ox: panX, oy: panY };
    }
  };

  const onPointerMove = (evt) => {
    const rect = canvas.getBoundingClientRect();
    const sx = evt.clientX - rect.left;
    const sy = evt.clientY - rect.top;

    if (dragNode) {
      didDrag = true;
      const w = screenToWorld(sx, sy);
      dragNode.x = w.x;
      dragNode.y = w.y;
      kick(0.3);
      return;
    }
    if (isPanning) {
      didDrag = true;
      panX = panStart.ox + (evt.clientX - panStart.x);
      panY = panStart.oy + (evt.clientY - panStart.y);
      paint();
      return;
    }
    const hit = hitTest(sx, sy);
    if (hit !== hoverNode) {
      hoverNode = hit;
      canvas.style.cursor = hit ? "pointer" : "grab";
      paint();
    }
    if (hit && tooltip) {
      tooltip.hidden = false;
      tooltip.innerHTML = `<strong>${esc(hit.label)}</strong>${hit.meta ? `<div class="tip-sub">${esc(hit.meta)}</div>` : ""}`;
      tooltip.style.left = Math.min(width - 250, Math.max(10, sx + 14)) + "px";
      tooltip.style.top = Math.max(10, sy - 34) + "px";
    } else if (tooltip) {
      tooltip.hidden = true;
    }
  };

  const onPointerUp = (evt) => {
    if (dragNode && !didDrag && callbacks.onNodeClick) {
      callbacks.onNodeClick(dragNode);
    }
    dragNode = null;
    isPanning = false;
  };

  const onWheel = (evt) => {
    evt.preventDefault();
    const rect = canvas.getBoundingClientRect();
    const sx = evt.clientX - rect.left;
    const sy = evt.clientY - rect.top;
    const factor = evt.deltaY < 0 ? 1.12 : 0.89;
    const next = Math.max(0.45, Math.min(2.8, scale * factor));
    panX = sx - ((sx - panX) / scale) * next;
    panY = sy - ((sy - panY) / scale) * next;
    scale = next;
    paint();
  };

  const onLeave = () => {
    hoverNode = null;
    dragNode = null;
    isPanning = false;
    if (tooltip) tooltip.hidden = true;
    paint();
  };

  canvas.addEventListener("pointerdown", onPointerDown);
  window.addEventListener("pointermove", onPointerMove);
  window.addEventListener("pointerup", onPointerUp);
  canvas.addEventListener("wheel", onWheel, { passive: false });
  canvas.addEventListener("pointerleave", onLeave);

  // Measure initial container & start
  const rect = canvas.getBoundingClientRect();
  if (rect.width > 40 && rect.height > 40) {
    width = Math.round(rect.width);
    height = Math.round(rect.height);
  }
  initPositions();
  kick(1);

  const ro = new ResizeObserver(() => {
    if (!destroyed) paint();
  });
  ro.observe(canvas);

  return () => {
    destroyed = true;
    if (rafId) cancelAnimationFrame(rafId);
    ro.disconnect();
    window.removeEventListener("pointermove", onPointerMove);
    window.removeEventListener("pointerup", onPointerUp);
  };
}
