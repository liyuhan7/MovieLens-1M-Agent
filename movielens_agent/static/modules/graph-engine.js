import { esc } from "./constants.js";

/* Typed node aesthetics for the deep-slate drafting stage */
const NODE_STYLES = {
  seed:      { fill: "#ef4444", stroke: "#fca5a5", glow: "rgba(239, 68, 68, 0.35)", label: "核心节点", shape: "circle" },
  user:      { fill: "#f59e0b", stroke: "#fde68a", glow: "rgba(245, 158, 11, 0.32)", label: "目标用户", shape: "circle" },
  candidate: { fill: "#10b981", stroke: "#a7f3d0", glow: "rgba(16, 185, 129, 0.32)", label: "推荐电影", shape: "diamond" },
  ranked:    { fill: "#10b981", stroke: "#a7f3d0", glow: "rgba(16, 185, 129, 0.32)", label: "关联节点", shape: "diamond" },
  movie:     { fill: "#38bdf8", stroke: "#bae6fd", glow: "rgba(56, 189, 248, 0.25)", label: "电影", shape: "circle" },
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

const NODE_FONT = '"PingFang SC","Microsoft YaHei","Segoe UI",sans-serif';
const isFocal = (node) => node.type === "seed" || node.type === "user";
const overlaps = (a, b) => a.x < b.x + b.w && a.x + a.w > b.x && a.y < b.y + b.h && a.y + a.h > b.y;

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

  const listeners = new AbortController();
  const listen = (el, event, handler, options = {}) => el?.addEventListener(event, handler, { ...options, signal: listeners.signal });
  const nodes = (spec.nodes || []).map((n) => ({
    ...n,
    radius: n.radius || (n.type === "seed" || n.type === "user" ? 13 : n.type === "genre" ? 11 : 9),
    x: 0,
    y: 0,
    vx: 0,
    vy: 0,
    pinned: false,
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

  const degree = new Map(nodes.map((n) => [n.id, 0]));
  for (const e of edges) {
    degree.set(e.s.id, degree.get(e.s.id) + 1);
    degree.set(e.t.id, degree.get(e.t.id) + 1);
  }
  const labelOrder = [...nodes].sort((a, b) =>
    Number(isFocal(b)) - Number(isFocal(a)) || (b.labelPriority ?? degree.get(b.id)) - (a.labelPriority ?? degree.get(a.id))
  );

  const presentTypes = [...new Set(nodes.map((n) => n.type || "movie"))];
  const hiddenTypes = new Set();

  let layoutMode = spec.defaultLayout || "force"; // "force" | "radial"
  let width = 0;
  let height = 0;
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

  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
  const compactHub = () => spec.spread && width < 500;
  const nodeRadius = (node) => node.radius * (compactHub() ? 0.72 : 1);

  function initPositions() {
    const cx = width / 2;
    const cy = (height - 30) / 2;
    if (layoutMode === "radial") {
      // Group by priority ring: seed/user at center, middle ring, outer ring
      const centerNodes = nodes.filter((n) => n.type === "seed" || n.type === "user");
      const midNodes = nodes.filter((n) => n.type === "history" || n.type === "genre" || n.type === "witness");
      const outerNodes = nodes.filter((n) => !centerNodes.includes(n) && !midNodes.includes(n));
      const baseR = Math.min(width, height) * 0.35;

      centerNodes.forEach((n, i) => {
        const angle = (i / Math.max(centerNodes.length, 1)) * Math.PI * 2;
        const r = centerNodes.length === 1 ? 0 : 28;
        n.x = cx + r * Math.cos(angle);
        n.y = cy + r * Math.sin(angle);
        n.vx = n.vy = 0;
      });
      if (midNodes.length) {
        const rMid = baseR * 0.68;
        midNodes.forEach((n, i) => {
          const a = ((i + 0.5) / midNodes.length) * Math.PI * 2 - Math.PI / 2;
          n.x = cx + rMid * Math.cos(a);
          n.y = cy + rMid * Math.sin(a);
          n.vx = n.vy = 0;
        });
      }
      const rOut = midNodes.length ? baseR * 1.1 : baseR;
      outerNodes.forEach((n, i) => {
        const a = (i / Math.max(outerNodes.length, 1)) * Math.PI * 2 - Math.PI / 2;
        n.x = cx + rOut * Math.cos(a);
        n.y = cy + rOut * Math.sin(a);
        n.vx = n.vy = 0;
      });
      alpha = 0;
    } else {
      const r = Math.min(width, height) * 0.30;
      const aspect = spec.spread ? Math.min(1.6, width / height) : 1;
      nodes.forEach((n, i) => {
        if (spec.spread && n.type === "seed") {
          n.x = cx;
          n.y = cy;
          n.pinned = true;
        } else if (isFocal(n)) {
          n.x = cx + (i % 2 === 0 ? -6 : 6);
          n.y = cy + (i % 3 === 0 ? -4 : 4);
        } else {
          const a = (i / Math.max(nodes.length, 1)) * Math.PI * 2;
          const jitter = 0.65 + ((i * 37) % 10) / 15;
          n.x = cx + r * aspect * jitter * Math.cos(a);
          n.y = cy + r * jitter * Math.sin(a);
        }
        n.vx = n.vy = 0;
      });
      alpha = 1;
      if (spec.spread || reducedMotion.matches) settlePhysics();
    }
  }

  function settlePhysics() {
    while (alpha > 0.012) stepPhysics();
    alpha = 0;
  }

  function stepPhysics(stepScale = 1) {
    if (layoutMode !== "force" || nodes.length < 2) { alpha = 0; return; }
    const cx = width / 2;
    const cy = (height - 30) / 2;
    const repulsion = (spec.spread && !compactHub() ? 5600 : 2600) + nodes.length * 45;
    const idealLen = spec.spread
      ? Math.max(80, Math.min(164, Math.min(width, height) * (compactHub() ? 0.3 : 0.39)))
      : Math.max(72, Math.min(132, Math.min(width, height) * 0.28));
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
        const focalGap = spec.spread && (isFocal(a) || isFocal(b)) ? 16 : 0;
        const minDist = nodeRadius(a) + nodeRadius(b) + (spec.spread && !compactHub() ? 32 : 26) + focalGap;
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

    const pad = 30;
    for (const n of nodes) {
      if (hiddenTypes.has(n.type)) continue;
      if (n === dragNode || n.pinned) {
        n.vx = 0;
        n.vy = 0;
        continue;
      }
      // Gentle center gravity (stronger for seed/user)
      const g = (n.type === "seed" || n.type === "user") ? 0.045 : 0.014;
      n.vx += (cx - n.x) * g * (spec.spread && !isFocal(n) ? 0.52 : 1) * alpha * stepScale;
      n.vy += (cy - n.y) * g * alpha * stepScale;
      n.vx *= damping;
      n.vy *= damping;
      n.x += Math.max(-18, Math.min(18, n.vx));
      n.y += Math.max(-18, Math.min(18, n.vy));
      n.x = Math.max(pad, Math.min(width - pad, n.x));
      n.y = Math.max(compactHub() ? 44 : pad, Math.min(height - pad - 24, n.y));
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
      if (Math.hypot(n.x - x, n.y - y) <= nodeRadius(n) + 6 / scale) return n;
    }
    return null;
  }

  function paintLabels(ctx, visible) {
    if (hoverNode) return;
    const labelBoxes = [];
    const blocked = visible.map((n) => {
      const r = (nodeRadius(n) + 2) * scale;
      return { x: n.x * scale + panX - r, y: n.y * scale + panY - r, w: r * 2, h: r * 2 };
    });
    if (legendEl?.offsetWidth) {
      blocked.push({ x: legendEl.offsetLeft, y: legendEl.offsetTop, w: legendEl.offsetWidth, h: legendEl.offsetHeight });
    }
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    const limit = spec.spread ? (compactHub() ? 9 : 15) : visible.length;
    for (const n of labelOrder) {
      if (labelBoxes.length >= limit) break;
      if (hiddenTypes.has(n.type)) continue;
      const focal = isFocal(n);
      const maxTextWidth = focal ? Math.min(185, width * 0.56) : Math.min(144, width * 0.37);
      ctx.font = `${focal ? 650 : 500} 12px ${NODE_FONT}`;
      let title = n.label || "";
      if (!title) continue;
      if (ctx.measureText(title).width > maxTextWidth) {
        const chars = Array.from(title);
        while (chars.length && ctx.measureText(`${chars.join("")}…`).width > maxTextWidth) chars.pop();
        title = `${chars.join("").trimEnd()}…`;
      }
      const w = Math.ceil(ctx.measureText(title).width) + 10;
      const h = 20;
      const x = n.x * scale + panX;
      const y = n.y * scale + panY;
      const gap = (nodeRadius(n) + 3) * scale + 3;
      const anchors = [
        [x - w / 2, y + gap], [x - w / 2, y - gap - h],
        [x + gap, y - h / 2], [x - gap - w, y - h / 2],
        [x + gap * 0.72, y + gap * 0.72], [x - w - gap * 0.72, y - h - gap * 0.72],
      ];
      if (compactHub() && focal) anchors.push([(width - w) / 2, 7]);
      const box = anchors.map(([x, y]) => ({ x, y, w, h })).find((b) =>
        b.x >= 5 && b.y >= 5 && b.x + w <= width - 5 && b.y + h <= height - 5 &&
        !blocked.some((other) => overlaps(b, other)) && !labelBoxes.some((other) => overlaps(b, other))
      );
      if (!box) continue;
      labelBoxes.push(box);
      ctx.fillStyle = focal ? "#26334a" : "rgba(15, 23, 42, 0.92)";
      ctx.beginPath();
      ctx.roundRect(box.x, box.y, w, h, 4);
      ctx.fill();
      ctx.fillStyle = focal ? "#fff" : "#dbe7f6";
      ctx.fillText(title, box.x + w / 2, box.y + h / 2);
    }
  }

  function paint() {
    if (destroyed || !width || !height) return;
    const ratio = window.devicePixelRatio || 1;
    const bufferWidth = Math.round(width * ratio);
    const bufferHeight = Math.round(height * ratio);
    if (canvas.width !== bufferWidth) canvas.width = bufferWidth;
    if (canvas.height !== bufferHeight) canvas.height = bufferHeight;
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

    const hoverEdge = hoverNode && edges.reduce((best, e) => {
      if ((e.s !== hoverNode && e.t !== hoverNode) || hiddenTypes.has(e.s.type) || hiddenTypes.has(e.t.type) || !e.label) return best;
      return !best || e.weight > best.weight ? e : best;
    }, null);

    // Draw edges
    ctx.globalAlpha = compactHub() && !hoverNode ? 0.7 : 1;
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
        const ax = e.t.x - Math.cos(angle) * (nodeRadius(e.t) + 5);
        const ay = e.t.y - Math.sin(angle) * (nodeRadius(e.t) + 5);
        ctx.beginPath();
        ctx.moveTo(ax, ay);
        ctx.lineTo(ax - 6 * Math.cos(angle - 0.4), ay - 6 * Math.sin(angle - 0.4));
        ctx.lineTo(ax - 6 * Math.cos(angle + 0.4), ay - 6 * Math.sin(angle + 0.4));
        ctx.closePath();
        ctx.fillStyle = isHot ? "#7dd3fc" : (EDGE_COLORS[e.type] || "#94a3b8");
        ctx.fill();
      }

      // Edge label only on hovered edges for clean legibility
      if (e === hoverEdge) {
        const mx = (e.s.x + e.t.x) / 2;
        const my = (e.s.y + e.t.y) / 2;
        ctx.font = `600 ${12 / scale}px ${NODE_FONT}`;
        const tw = ctx.measureText(e.label).width;
        ctx.fillStyle = "rgba(15, 23, 42, 0.86)";
        ctx.fillRect(mx - tw / 2 - 4 / scale, my - 9 / scale, tw + 8 / scale, 18 / scale);
        ctx.fillStyle = "#bae6fd";
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText(e.label, mx, my);
      }
    }

    // Draw nodes
    ctx.globalAlpha = 1;
    const visible = nodes.filter((n) => !hiddenTypes.has(n.type));
    for (const n of visible) {
      const st = NODE_STYLES[n.type] || NODE_STYLES.movie;
      const fill = n.color || st.fill;
      const isHot = hoverNode && hoverNode.id === n.id;
      const isAdj = !hoverNode || adjNodes.has(n.id);
      const r = nodeRadius(n) + (isHot ? 2.5 : 0);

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

      ctx.restore();
    }

    ctx.restore();
    paintLabels(ctx, visible);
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
    if (reducedMotion.matches) {
      settlePhysics();
      paint();
      return;
    }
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
    listen(legendEl, "click", (evt) => {
      const btn = evt.target.closest("[data-node-type]");
      if (!btn) return;
      const t = btn.dataset.nodeType;
      if (hiddenTypes.has(t)) hiddenTypes.delete(t);
      else hiddenTypes.add(t);
      btn.classList.toggle("is-muted", hiddenTypes.has(t));
      btn.setAttribute("aria-pressed", String(!hiddenTypes.has(t)));
      clearHover();
      paint();
    });
  }

  // Toolbar controls
  container.querySelectorAll("[data-graph-layout]").forEach((btn) => {
    btn.setAttribute("aria-selected", String(btn.dataset.graphLayout === layoutMode));
    listen(btn, "click", () => {
      layoutMode = btn.dataset.graphLayout;
      container.querySelectorAll("[data-graph-layout]").forEach((b) => {
        b.setAttribute("aria-selected", String(b === btn));
      });
      resetLayout();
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

  function resetLayout() {
    scale = 1;
    panX = 0;
    panY = 0;
    nodes.forEach((n) => { n.pinned = false; });
    clearHover();
    if (!width || !height) return;
    initPositions();
    if (alpha > 0.012) kick(alpha);
    else paint();
  }

  listen(container.querySelector("[data-graph-action='zoom-in']"), "click", () => zoomBy(1.22));
  listen(container.querySelector("[data-graph-action='zoom-out']"), "click", () => zoomBy(0.82));
  listen(container.querySelector("[data-graph-action='reset']"), "click", resetLayout);
  listen(container.querySelector("[data-graph-action='export']"), "click", () => {
    const link = document.createElement("a");
    link.download = `movielens-knowledge-graph.png`;
    link.href = canvas.toDataURL("image/png");
    link.click();
  });

  // Pointer interactions
  const onPointerDown = (evt) => {
    if (evt.button !== 0) return;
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

  function showHover(node, x, y) {
    if (node !== hoverNode) {
      hoverNode = node;
      canvas.style.cursor = node ? "pointer" : "grab";
      paint();
      if (node && tooltip) {
        tooltip.innerHTML = `<strong>${esc(node.label)}</strong>${node.meta ? `<div class="tip-sub">${esc(node.meta)}</div>` : ""}`;
      }
    }
    if (!tooltip) return;
    tooltip.hidden = !node;
    if (!node) return;
    const tooltipWidth = tooltip.offsetWidth;
    const tooltipHeight = tooltip.offsetHeight;
    const right = x + tooltipWidth + 24 <= width;
    const left = Math.max(8, right ? x + 14 : x - tooltipWidth - 14);
    tooltip.style.left = `${Math.min(width - tooltipWidth - 8, left)}px`;
    tooltip.style.top = `${Math.max(8, Math.min(height - tooltipHeight - 8, y - tooltipHeight - 12))}px`;
  }

  function clearHover() {
    showHover(null);
    canvas.removeAttribute("aria-describedby");
  }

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
    if (evt.target === canvas) showHover(hitTest(sx, sy), sx, sy);
  };

  const onPointerUp = () => {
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
    clearHover();
  };

  listen(canvas, "pointerdown", onPointerDown);
  listen(window, "pointermove", onPointerMove);
  listen(window, "pointerup", onPointerUp);
  listen(window, "pointercancel", () => { dragNode = null; isPanning = false; });
  listen(canvas, "wheel", onWheel, { passive: false });
  listen(canvas, "pointerleave", onLeave);
  listen(canvas, "blur", clearHover);
  listen(canvas, "keydown", (evt) => {
    if (evt.key === "Enter" && hoverNode && callbacks.onNodeClick) {
      evt.preventDefault();
      callbacks.onNodeClick(hoverNode);
    } else if (["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(evt.key)) {
      const visible = labelOrder.filter((n) => !hiddenTypes.has(n.type));
      if (!visible.length) return;
      evt.preventDefault();
      const step = ["ArrowLeft", "ArrowUp"].includes(evt.key) ? -1 : 1;
      const index = hoverNode ? (visible.indexOf(hoverNode) + step + visible.length) % visible.length : 0;
      const node = visible[index];
      showHover(node, node.x * scale + panX, node.y * scale + panY);
      if (tooltip?.id) canvas.setAttribute("aria-describedby", tooltip.id);
    }
  });

  function resize() {
    const rect = canvas.getBoundingClientRect();
    if (destroyed || !rect.width || !rect.height) return;
    const nextWidth = Math.round(rect.width);
    const nextHeight = Math.round(rect.height);
    if (nextWidth === width && nextHeight === height) return;
    const first = !width || !height;
    if (!first) {
      nodes.forEach((node) => {
        node.x *= nextWidth / width;
        node.y *= nextHeight / height;
      });
      panX *= nextWidth / width;
      panY *= nextHeight / height;
    }
    width = nextWidth;
    height = nextHeight;
    if (first) resetLayout();
    else paint();
  }

  const ro = new ResizeObserver(resize);
  resize();
  ro.observe(canvas);

  return () => {
    destroyed = true;
    listeners.abort();
    clearHover();
    if (rafId) cancelAnimationFrame(rafId);
    ro.disconnect();
  };
}
