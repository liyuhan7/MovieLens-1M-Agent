import { clusterColor, esc, fmt, SCI_PALETTE } from "./constants.js";

/**
 * Multi-series precision SVG Radar Chart.
 * axes: [{ label: string }]
 * series: [{ name: string, color: string, fillOpacity?: number, dashed?: boolean, values: number[] (0..maxVal) }]
 */
export function renderRadarChart({ axes, series, maxVal = 100, size = 270 }) {
  if (!axes || axes.length < 3) return "";
  const cx = size / 2;
  const cy = size / 2;
  const radius = size * 0.29;
  const n = axes.length;
  const levels = 4;

  const point = (idx, val) => {
    const angle = (Math.PI * 2 * idx) / n - Math.PI / 2;
    const ratio = Math.max(0, Math.min(1, val / maxVal));
    return [cx + radius * ratio * Math.cos(angle), cy + radius * ratio * Math.sin(angle)];
  };

  const labelPoint = (idx, factor = 1.24) => {
    const angle = (Math.PI * 2 * idx) / n - Math.PI / 2;
    return [cx + radius * factor * Math.cos(angle), cy + radius * factor * Math.sin(angle)];
  };

  let gridSvg = "";
  for (let l = 1; l <= levels; l++) {
    const rVal = (maxVal * l) / levels;
    const pts = axes.map((_, i) => point(i, rVal).map((v) => v.toFixed(1)).join(",")).join(" ");
    gridSvg += `<polygon points="${pts}" fill="none" stroke="#dde4ee" stroke-width="1"/>`;
  }
  const spokes = axes.map((ax, i) => {
    const [x, y] = point(i, maxVal);
    const [lx, ly] = labelPoint(i, 1.24);
    const anchor = lx < cx - 10 ? "end" : lx > cx + 10 ? "start" : "middle";
    return `
      <line x1="${cx}" y1="${cy}" x2="${x.toFixed(1)}" y2="${y.toFixed(1)}" stroke="#dde4ee" stroke-width="1"/>
      <text x="${lx.toFixed(1)}" y="${ly.toFixed(1)}" text-anchor="${anchor}" dominant-baseline="central" fill="#334155" font-size="11.5" font-weight="600">${esc(ax.label)}</text>
    `;
  }).join("");

  const polys = series.map((s) => {
    const coords = s.values.map((v, i) => point(i, v ?? 0));
    const pts = coords.map((p) => p.map((v) => v.toFixed(1)).join(",")).join(" ");
    const dots = coords.map(([x, y]) => `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="3" fill="${s.color}" stroke="#ffffff" stroke-width="1.2"/>`).join("");
    return `
      <polygon points="${pts}" fill="${s.color}" fill-opacity="${s.fillOpacity ?? 0.14}" stroke="${s.color}" stroke-width="2" ${s.dashed ? 'stroke-dasharray="4 3"' : ""}/>
      ${dots}
    `;
  }).join("");

  const legend = series.length > 1
    ? `<div class="chart-legend">${series.map((s) => `<span><i style="background:${s.color}"></i>${esc(s.name)}</span>`).join("")}</div>`
    : "";

  return `${legend}<svg class="svg-chart" viewBox="0 0 ${size} ${size}" style="max-width:${size}px;margin:0 auto" role="img" aria-label="多维雷达对比图">${gridSvg}${spokes}${polys}</svg>`;
}

/**
 * Precision SVG Horizontal Grouped Bar Chart.
 * groups: [{ label: string, values: number[], display?: string[] }]
 * series: [{ name: string, color: string }]
 */
export function renderGroupedBarChart({ groups, series, maxVal = null, digits = 4 }) {
  if (!groups || !groups.length) return "";
  const allVals = groups.flatMap((g) => g.values.filter((v) => typeof v === "number" && Number.isFinite(v)));
  const max = maxVal ?? Math.max(...allVals, 1e-6);
  const sCount = series.length;
  const barH = sCount === 1 ? 14 : 10;
  const gap = 4;
  const groupH = sCount * barH + (sCount - 1) * gap + 18;
  const w = 520;
  const labelW = 112;
  const valW = 66;
  const plotW = w - labelW - valW - 14;
  const h = groups.length * groupH + 14;

  const gridLines = [0, 0.25, 0.5, 0.75, 1].map((t) => {
    const x = labelW + t * plotW;
    return `<line x1="${x.toFixed(1)}" y1="4" x2="${x.toFixed(1)}" y2="${h - 6}" stroke="#eef2f6" stroke-width="1"/>`;
  }).join("");

  const rows = groups.map((g, gi) => {
    const y0 = gi * groupH + 8;
    const midY = y0 + (sCount * barH + (sCount - 1) * gap) / 2;
    const bars = series.map((s, si) => {
      const val = g.values[si];
      const by = y0 + si * (barH + gap);
      const hasVal = typeof val === "number" && Number.isFinite(val);
      const bw = hasVal ? Math.max(3, (val / max) * plotW) : 0;
      const txt = g.display?.[si] ?? (hasVal ? fmt(val, digits) : "待评测");
      return `
        ${hasVal ? `<rect x="${labelW}" y="${by}" width="${bw.toFixed(1)}" height="${barH}" rx="2" fill="${s.color}"/>` : ""}
        <text x="${(labelW + (hasVal ? bw + 6 : 2)).toFixed(1)}" y="${(by + barH / 2 + 0.5).toFixed(1)}" dominant-baseline="central" fill="${hasVal ? "#334155" : "#94a3b8"}" font-size="11.5" font-variant-numeric="tabular-nums">${esc(txt)}</text>
      `;
    }).join("");
    return `
      <text x="${labelW - 10}" y="${midY.toFixed(1)}" text-anchor="end" dominant-baseline="central" fill="#0f172a" font-size="12" font-weight="600">${esc(g.label)}</text>
      ${bars}
    `;
  }).join("");

  const legend = series.length > 1
    ? `<div class="chart-legend">${series.map((s) => `<span><i style="background:${s.color}"></i>${esc(s.name)}</span>`).join("")}</div>`
    : "";

  return `${legend}<svg class="svg-chart" viewBox="0 0 ${w} ${h}" role="img" aria-label="指标对比条形图">${gridLines}${rows}</svg>`;
}

/**
 * Dual-Model Decision Threshold Probability Ruler (0% .. 100% with 50% threshold).
 */
export function renderProbabilityRuler(items) {
  const valid = items.filter((x) => x.status === "SUCCESS");
  if (!valid.length) return "";
  const w = 520;
  const h = 44 + valid.length * 40;
  const left = 96;
  const right = 68;
  const plotW = w - left - right;
  const midX = left + plotW * 0.5;

  const ticks = [0, 0.25, 0.5, 0.75, 1].map((t) => {
    const x = left + t * plotW;
    return `
      <line x1="${x}" y1="22" x2="${x}" y2="${h - 14}" stroke="${t === 0.5 ? "#9a5b08" : "#dde4ee"}" stroke-width="${t === 0.5 ? 1.5 : 1}" ${t === 0.5 ? 'stroke-dasharray="4 3"' : ""}/>
      <text x="${x}" y="13" text-anchor="middle" fill="${t === 0.5 ? "#9a5b08" : "#52627a"}" font-size="11" font-weight="${t === 0.5 ? "700" : "500"}">${t === 0.5 ? "阈值 50%" : `${t * 100}%`}</text>
    `;
  }).join("");

  const tracks = valid.map((item, idx) => {
    const y = 40 + idx * 40;
    const prob = item.result.positive_probability;
    const isHigh = item.result.predicted_class === 1;
    const px = left + Math.max(0, Math.min(1, prob)) * plotW;
    const color = idx === 0 ? SCI_PALETTE[0] : SCI_PALETTE[1];
    return `
      <text x="${left - 10}" y="${y}" text-anchor="end" dominant-baseline="central" fill="#0f172a" font-size="12.5" font-weight="600">${esc(item.label)}</text>
      <rect x="${left}" y="${y - 5}" width="${plotW}" height="10" rx="5" fill="#eef2f6"/>
      <rect x="${left}" y="${y - 5}" width="${Math.max(2, px - left).toFixed(1)}" height="10" rx="5" fill="${color}" fill-opacity="0.28"/>
      <circle cx="${px.toFixed(1)}" cy="${y}" r="6.5" fill="${color}" stroke="#ffffff" stroke-width="2"/>
      <text x="${left + plotW + 10}" y="${y}" dominant-baseline="central" fill="${isHigh ? "#126b4e" : "#9a5b08"}" font-size="12.5" font-weight="700" font-variant-numeric="tabular-nums">${(prob * 100).toFixed(1)}%</text>
    `;
  }).join("");

  return `<svg class="svg-chart" viewBox="0 0 ${w} ${h}" role="img" aria-label="高分概率阈值标尺">${ticks}${tracks}</svg>`;
}

/**
 * Stacked Proportion Bar (used for Cleaning Dispositions & Temporal Split Axis).
 */
export function renderStackedBar(segments) {
  const total = segments.reduce((acc, s) => acc + (s.value || 0), 0);
  if (total <= 0) return "";
  const barHtml = segments
    .filter((s) => s.value > 0)
    .map((s) => {
      const pct = (s.value / total) * 100;
      return `<div class="stacked-seg" style="width:${Math.max(0.6, pct).toFixed(2)}%;background:${s.color}" title="${esc(s.label)}: ${fmt(s.value)} (${pct.toFixed(1)}%)"></div>`;
    }).join("");
  const metaHtml = segments.map((s) => {
    const pct = total ? ((s.value / total) * 100).toFixed(1) : "0.0";
    return `<span><i style="background:${s.color}"></i>${esc(s.label)} ${fmt(s.value)} (${pct}%)</span>`;
  }).join("");
  return `<div class="stacked-bar">${barHtml}</div><div class="stacked-meta">${metaHtml}</div>`;
}

/**
 * Interactive High-DPI 2D Scatter Canvas (Reduction & Clustering User Anchor Localization).
 * payload: { points: [[x,y,label,userId]], highlights: [{user_id,x,y,label}], groups: [{id,count,label,top_genres}] }
 */
export function mountScatterCanvas(wrapEl, payload, { onUserClick } = {}) {
  if (!wrapEl || !payload || !payload.points?.length) return () => {};
  const canvas = wrapEl.querySelector(".scatter-canvas");
  const tip = wrapEl.querySelector(".scatter-tooltip");
  const legendEl = wrapEl.querySelector(".scatter-legend");
  if (!canvas) return () => {};

  const pts = payload.points;
  const highlights = payload.highlights || [];
  const groups = payload.groups || [];
  const hiddenGroups = new Set();

  let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
  for (const [x, y] of pts) {
    if (x < minX) minX = x;
    if (x > maxX) maxX = x;
    if (y < minY) minY = y;
    if (y > maxY) maxY = y;
  }
  for (const h of highlights) {
    if (h.x < minX) minX = h.x;
    if (h.x > maxX) maxX = h.x;
    if (h.y < minY) minY = h.y;
    if (h.y > maxY) maxY = h.y;
  }
  const spanX = Math.max(1e-6, maxX - minX);
  const spanY = Math.max(1e-6, maxY - minY);

  let width = 420;
  let height = 280;
  const pad = { top: 18, right: 20, bottom: 26, left: 36 };
  let screenPts = [];
  let screenHighlights = [];
  let hoverItem = null;
  let destroyed = false;

  const toScreen = (x, y) => [
    pad.left + ((x - minX) / spanX) * (width - pad.left - pad.right),
    height - pad.bottom - ((y - minY) / spanY) * (height - pad.top - pad.bottom),
  ];

  function paint() {
    if (destroyed) return;
    const ratio = window.devicePixelRatio || 1;
    const rect = canvas.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    width = Math.round(rect.width);
    height = Math.round(rect.height);
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
    const ctx = canvas.getContext("2d");
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    ctx.clearRect(0, 0, width, height);

    // Subtle scientific coordinate grid
    ctx.strokeStyle = "#e8edf4";
    ctx.lineWidth = 1;
    for (let i = 0; i <= 4; i++) {
      const gx = pad.left + (i / 4) * (width - pad.left - pad.right);
      const gy = pad.top + (i / 4) * (height - pad.top - pad.bottom);
      ctx.beginPath();
      ctx.moveTo(gx, pad.top);
      ctx.lineTo(gx, height - pad.bottom);
      ctx.stroke();
      ctx.beginPath();
      ctx.moveTo(pad.left, gy);
      ctx.lineTo(width - pad.right, gy);
      ctx.stroke();
    }

    // Axes frame
    ctx.strokeStyle = "#c2cedd";
    ctx.beginPath();
    ctx.moveTo(pad.left, pad.top);
    ctx.lineTo(pad.left, height - pad.bottom);
    ctx.lineTo(width - pad.right, height - pad.bottom);
    ctx.stroke();

    // Axis ticks
    ctx.fillStyle = "#52627a";
    ctx.font = '500 10.5px "PingFang SC","Microsoft YaHei",sans-serif';
    ctx.textAlign = "center";
    ctx.fillText(fmt(minX, 1), pad.left, height - 9);
    ctx.fillText(fmt(maxX, 1), width - pad.right, height - 9);
    ctx.textAlign = "right";
    ctx.fillText(fmt(maxY, 1), pad.left - 5, pad.top + 8);
    ctx.fillText(fmt(minY, 1), pad.left - 5, height - pad.bottom);

    // Points
    screenPts = [];
    for (const p of pts) {
      const gid = p[2];
      if (hiddenGroups.has(gid)) continue;
      const [sx, sy] = toScreen(p[0], p[1]);
      screenPts.push({ sx, sy, x: p[0], y: p[1], gid, userId: p[3] });
      ctx.beginPath();
      ctx.arc(sx, sy, 2.4, 0, Math.PI * 2);
      ctx.fillStyle = clusterColor(gid);
      ctx.globalAlpha = highlights.length ? 0.36 : 0.66;
      ctx.fill();
    }
    ctx.globalAlpha = 1;

    // Highlighted queried user anchors (crosshair + glowing ring)
    screenHighlights = [];
    for (const h of highlights) {
      const [sx, sy] = toScreen(h.x, h.y);
      screenHighlights.push({ sx, sy, x: h.x, y: h.y, gid: h.label, userId: h.user_id, isHighlight: true });
      ctx.strokeStyle = "rgba(180, 35, 24, 0.35)";
      ctx.lineWidth = 1;
      ctx.setLineDash([3, 3]);
      ctx.beginPath();
      ctx.moveTo(pad.left, sy);
      ctx.lineTo(width - pad.right, sy);
      ctx.moveTo(sx, pad.top);
      ctx.lineTo(sx, height - pad.bottom);
      ctx.stroke();
      ctx.setLineDash([]);

      ctx.beginPath();
      ctx.arc(sx, sy, 9, 0, Math.PI * 2);
      ctx.fillStyle = "rgba(180, 35, 24, 0.16)";
      ctx.fill();

      ctx.beginPath();
      ctx.arc(sx, sy, 5, 0, Math.PI * 2);
      ctx.fillStyle = "#b42318";
      ctx.fill();
      ctx.lineWidth = 2;
      ctx.strokeStyle = "#ffffff";
      ctx.stroke();

      ctx.font = '700 11.5px "PingFang SC","Microsoft YaHei",sans-serif';
      ctx.fillStyle = "#0f172a";
      ctx.textAlign = "left";
      ctx.fillText(`#${h.user_id}`, Math.min(width - 54, sx + 9), Math.max(pad.top + 10, sy - 6));
    }

    if (hoverItem) {
      ctx.beginPath();
      ctx.arc(hoverItem.sx, hoverItem.sy, 6, 0, Math.PI * 2);
      ctx.strokeStyle = "#0f172a";
      ctx.lineWidth = 2;
      ctx.stroke();
    }
  }

  if (legendEl) {
    legendEl.innerHTML = groups.map((g) => `
      <button type="button" data-gid="${g.id}">
        <span class="legend-swatch" style="background:${clusterColor(g.id)}"></span>
        <span>${esc(g.label)} (${fmt(g.count)})</span>
      </button>
    `).join("");
    legendEl.addEventListener("click", (evt) => {
      const btn = evt.target.closest("[data-gid]");
      if (!btn) return;
      const gid = Number(btn.dataset.gid);
      if (hiddenGroups.has(gid)) hiddenGroups.delete(gid);
      else hiddenGroups.add(gid);
      btn.classList.toggle("is-muted", hiddenGroups.has(gid));
      paint();
    });
  }

  const findNearest = (mx, my) => {
    let best = null;
    let bestDist = 14;
    for (const h of screenHighlights) {
      const d = Math.hypot(h.sx - mx, h.sy - my);
      if (d < bestDist) { bestDist = d; best = h; }
    }
    if (best) return best;
    bestDist = 10;
    for (const p of screenPts) {
      const d = Math.hypot(p.sx - mx, p.sy - my);
      if (d < bestDist) { bestDist = d; best = p; }
    }
    return best;
  };

  canvas.addEventListener("mousemove", (evt) => {
    const rect = canvas.getBoundingClientRect();
    const mx = evt.clientX - rect.left;
    const my = evt.clientY - rect.top;
    const hit = findNearest(mx, my);
    if (hit !== hoverItem) {
      hoverItem = hit;
      canvas.style.cursor = hit ? "pointer" : "default";
      paint();
    }
    if (hit && tip) {
      const gInfo = groups.find((g) => g.id === hit.gid);
      tip.hidden = false;
      tip.innerHTML = `用户 #${hit.userId} · ${esc(gInfo?.label || ("群体 " + hit.gid))}<br>坐标 (${fmt(hit.x, 2)}, ${fmt(hit.y, 2)})`;
      tip.style.left = Math.min(width - 170, Math.max(8, hit.sx + 10)) + "px";
      tip.style.top = Math.max(8, hit.sy - 36) + "px";
    } else if (tip) {
      tip.hidden = true;
    }
  });

  canvas.addEventListener("mouseleave", () => {
    hoverItem = null;
    if (tip) tip.hidden = true;
    paint();
  });

  canvas.addEventListener("click", (evt) => {
    if (!onUserClick) return;
    const rect = canvas.getBoundingClientRect();
    const hit = findNearest(evt.clientX - rect.left, evt.clientY - rect.top);
    if (hit) onUserClick(hit.userId);
  });

  paint();
  const ro = new ResizeObserver(() => { if (!destroyed) paint(); });
  ro.observe(canvas);
  return () => { destroyed = true; ro.disconnect(); };
}
