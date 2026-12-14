import {
  ACTION_LABELS,
  ALG_LABELS,
  apiJson,
  DIM_LABELS,
  entityBtn,
  esc,
  fmt,
  fmtBytes,
  METRIC_LABELS,
  SCI_PALETTE,
  STATE_LABELS,
  statusTone,
} from "./constants.js";
import {
  mountScatterCanvas,
  renderGroupedBarChart,
  renderProbabilityRuler,
  renderRadarChart,
  renderStackedBar,
} from "./charts.js";
import { mountKnowledgeGraph } from "./graph-engine.js";
import {
  buildClassificationInsight,
  buildCleaningInsight,
  buildClusteringInsight,
  buildCommunityInsight,
  buildLinkInsight,
  buildRecommendInsight,
  buildReductionInsight,
  getAlgorithmGuide,
  metricTip,
  renderInsightStrip,
} from "./narratives.js";

function graphPanelShell({ id, title, toggles = [], defaultLayout = "force", compact = false }) {
  const toggleHtml = toggles.length > 1
    ? `<div class="stage-seg" role="tablist">${toggles.map((t, i) => `
        <button type="button" role="tab" aria-selected="${i === 0}" data-graph-mode="${esc(t.key)}">${esc(t.label)}</button>
      `).join("")}</div>`
    : "";
  return `
    <div class="panel graph-panel" id="${esc(id)}">
      <div class="graph-toolbar">
        <h3>${esc(title)}</h3>
        <div class="graph-toolbar-right">
          <div class="graph-modes">
            ${toggleHtml}
            <div class="stage-seg" role="tablist" aria-label="图谱布局">
              <button type="button" role="tab" aria-selected="${defaultLayout === "force"}" data-graph-layout="force">力导向</button>
              <button type="button" role="tab" aria-selected="${defaultLayout === "radial"}" data-graph-layout="radial">径向</button>
            </div>
          </div>
          <div class="graph-actions">
            <button type="button" class="stage-btn" data-graph-action="zoom-in" title="放大">+</button>
            <button type="button" class="stage-btn" data-graph-action="zoom-out" title="缩小">−</button>
            <button type="button" class="stage-btn" data-graph-action="reset">重置</button>
            <button type="button" class="stage-btn" data-graph-action="export" aria-label="导出图谱">导出</button>
          </div>
        </div>
      </div>
      <div class="graph-viewport ${compact ? "is-compact" : ""}">
        <canvas class="graph-canvas" tabindex="0" aria-label="${esc(title)}"></canvas>
        <div class="graph-legend"></div>
        <div class="graph-tooltip" id="${esc(id)}-tooltip" role="tooltip" hidden></div>
      </div>
    </div>
  `;
}

/* ---------- 0. System Overview Canvas ---------- */
export function renderOverviewHtml(sys) {
  const alerts = [];
  for (const [k, name] of [["cleaning", "数据清洗"], ["analytics", "用户模型"], ["graph", "知识图谱"]]) {
    if (sys[k]?.status !== "READY") {
      alerts.push(`${name}异常（${STATE_LABELS[sys[k]?.status] || sys[k]?.status}）：${sys[k]?.reason || "请检查数据产物"}`);
    }
  }
  const c = sys.cleaning || {};
  const a = sys.analytics || {};
  const g = sys.graph || {};
  const split = c.split || g.split || {};
  const comp = c.dataset_composite || {};

  const chevron = `<svg class="rail-chevron" width="14" height="14" viewBox="0 0 16 16" fill="none" aria-hidden="true"><path d="M5 6.5L8 9.5L11 6.5" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
  const splitBar = renderStackedBar([
    { label: `训练期 (≤ ${(split.t1 || "").slice(0, 10) || "T1"})`, value: split.train || 0, color: SCI_PALETTE[0] },
    { label: `验证期 (≤ ${(split.t2 || "").slice(0, 10) || "T2"})`, value: split.valid || 0, color: SCI_PALETTE[1] },
    { label: "测试期", value: split.test || 0, color: SCI_PALETTE[2] },
  ]);

  const evalGroups = [
    {
      label: "分类 ROC-AUC",
      values: [a.classification?.logistic_regression?.test_metrics?.roc_auc, a.classification?.decision_tree?.test_metrics?.roc_auc],
    },
    {
      label: "社区模块度",
      values: [g.evaluation_summary?.community?.kmeans?.modularity, g.evaluation_summary?.community?.agglomerative?.modularity],
    },
    {
      label: "推荐 NDCG@10",
      values: [g.evaluation_summary?.recommend?.content?.ndcg_at_k, g.evaluation_summary?.recommend?.item_item?.ndcg_at_k],
    },
    {
      label: "链接共高分召回",
      values: [g.evaluation_summary?.link?.pagerank?.held_out_colike_recall_at_k, g.evaluation_summary?.link?.random_walk?.held_out_colike_recall_at_k],
    },
  ];
  const benchChart = renderGroupedBarChart({
    groups: evalGroups,
    series: [
      { name: "算法一（逻辑回归 / K-Means / 内容 / PageRank）", color: SCI_PALETTE[0] },
      { name: "算法二（决策树 / 凝聚层次 / Item-Item / 随机游走）", color: SCI_PALETTE[1] },
    ],
    maxVal: 1,
    digits: 4,
  });

  return `
    ${alerts.length ? `<div class="alert-strip" data-tone="bad">${alerts.map(esc).join("<br>")}</div>` : ""}

    <div class="panel overview-summary">
      <div class="panel-head">
        <h3>数据规模</h3>
        <span class="panel-meta">训练截止 ${esc((split.t1 || "").slice(0, 10) || "-")}</span>
      </div>
      <div class="kpi-strip">
        <div class="kpi-cell">
          <span class="kpi-label">有效评分</span>
          <strong class="kpi-value">${fmt(c.row_change?.ratings?.clean)}</strong>
          <span class="kpi-sub is-ok">五维质量 ${fmt(comp.raw, 2)} → ${fmt(comp.clean, 2)}</span>
        </div>
        <div class="kpi-cell">
          <span class="kpi-label">图谱用户</span>
          <strong class="kpi-value">${fmt(g.entities?.users)}</strong>
          <span class="kpi-sub">已分群 ${fmt(g.coverage?.users_with_derived_clusters)} 位</span>
        </div>
        <div class="kpi-cell">
          <span class="kpi-label">图谱电影</span>
          <strong class="kpi-value">${fmt(g.entities?.movies)}</strong>
          <span class="kpi-sub">覆盖 ${fmt(g.entities?.genres)} 种类型</span>
        </div>
        <div class="kpi-cell">
          <span class="kpi-label">电影关联</span>
          <strong class="kpi-value">${fmt(g.relations?.MOVIE_SIMILARITY)}</strong>
          <span class="kpi-sub">训练期评分 ${fmt(g.relations?.RATED)}</span>
        </div>
      </div>
    </div>

    ${g.status === "READY" ? graphPanelShell({
      id: "overview-kg-panel",
      title: "电影知识图谱",
      toggles: [
        { key: "hub", label: "核心网络" },
        { key: "schema", label: "图谱结构" },
      ],
      defaultLayout: "force",
    }) : ""}

    <div class="overview-notes">
      <details class="panel overview-disclosure">
        <summary>
          <strong>图谱校验</strong>
          <span class="sem-status" data-tone="${g.validation?.passed ? "ok" : "bad"}">${g.validation?.passed ? "7 项通过" : "校验异常"}</span>
          ${chevron}
        </summary>
        <div class="overview-note-body">
        ${splitBar}
        <dl class="kv-grid" style="margin-top:16px">
          <dt>孤立与未来评分边</dt>
          <dd class="num">孤立电影 ${fmt(g.coverage?.isolated_movie_nodes)} · 未来边 ${fmt(g.validation?.future_rating_edges)}</dd>
          <dt>重复与悬空外键</dt>
          <dd class="num">重复评分对 ${fmt(g.validation?.duplicate_rating_pairs)} · 悬空引用 ${fmt((g.validation?.orphan_users || 0) + (g.validation?.orphan_movies || 0))}</dd>
          <dt>去重跨期审计</dt>
          <dd class="num">移除重复 ${fmt(g.r7_time_audit?.dropped)} 条 · 跨期对 ${fmt(g.r7_time_audit?.cross_t1_pairs)}</dd>
        </dl>
        </div>
      </details>

      <details class="panel overview-disclosure">
        <summary>
          <strong>离线评测</strong>
          <span class="sem-status" data-tone="${g.evaluation_ready ? "neutral" : "warn"}">${g.evaluation_ready ? "4 项" : "待评测"}</span>
          ${chevron}
        </summary>
        <div class="overview-note-body">${benchChart}</div>
      </details>
    </div>
  `;
}

export async function mountOverviewInteractive(sys, { genreLabel, onEntityClick, registerCleanup }) {
  const panel = document.getElementById("overview-kg-panel");
  if (!panel || sys.graph?.status !== "READY") return;

  let hubData = null;
  let unmountCurrent = null;
  const g = sys.graph;

  const buildSchemaSpec = () => ({
    defaultLayout: "radial",
    nodes: [
      { id: "schema:movie", label: `电影 (${fmt(g.entities?.movies)})`, type: "seed", radius: 18, meta: "关联电影类型和相似影片" },
      { id: "schema:user", label: `用户 (${fmt(g.entities?.users)})`, type: "user", radius: 16, meta: "包含用户属性和观影偏好" },
      { id: "schema:genre", label: `类型 (${fmt(g.entities?.genres)})`, type: "genre", radius: 15, meta: "电影题材分类" },
      { id: "schema:cluster", label: `用户分群 (${fmt(sys.analytics?.clustering?.kmeans?.cluster_count)} 群)`, type: "witness", radius: 13, meta: "K-Means / DBSCAN 无监督用户偏好群体" },
      { id: "schema:community", label: `电影社区 (${fmt(g.selected_parameters?.communities)} 社区)`, type: "candidate", radius: 13, meta: "基于电影投影图谱的社区划分结构" },
    ],
    edges: [
      { source: "schema:user", target: "schema:movie", type: "RATED", weight: 0.9, label: `RATED (${fmt(g.relations?.RATED)})` },
      { source: "schema:movie", target: "schema:genre", type: "IN_GENRE", weight: 0.7, label: `IN_GENRE (${fmt(g.relations?.IN_GENRE)})` },
      { source: "schema:movie", target: "schema:community", type: "SIMILARITY", weight: 0.8, label: `SIMILARITY (${fmt(g.relations?.MOVIE_SIMILARITY)})` },
      { source: "schema:user", target: "schema:cluster", type: "CO_RATED", weight: 0.7, label: "BELONGS_TO" },
    ],
  });

  const buildHubSpec = (data) => {
    const maxDeg = Math.max(...(data.nodes || []).map((n) => n.degree || 1), 1);
    const nodes = [
      ...(data.nodes || []).map((m, idx) => ({
        id: `m:${m.movie_id}`,
        label: m.title,
        type: idx === 0 ? "seed" : "movie",
        radius: 8 + Math.round(((m.degree || 0) / maxDeg) * 7),
        entityKind: "movie",
        entityId: String(m.movie_id),
        labelPriority: m.degree || 0,
        meta: (m.genres || []).map(genreLabel).join("、"),
      })),
      ...(data.genres || []).map((gr) => ({
        id: `g:${gr.key}`,
        label: genreLabel(gr.key),
        type: "genre",
        radius: 11,
        entityKind: "genre",
        entityId: gr.key,
        meta: `电影类型 · 关联核心影片 ${gr.count} 部`,
      })),
    ];
    const edges = [
      ...(data.edges || []).map((e) => ({
        source: `m:${e.source}`,
        target: `m:${e.target}`,
        type: "SIMILARITY",
        weight: e.weight,
        label: `相似度 ${fmt(e.weight, 3)}`,
      })),
      ...(data.genre_edges || []).map((ge) => ({
        source: `m:${ge.source}`,
        target: `g:${ge.genre}`,
        type: "IN_GENRE",
        weight: 0.35,
        label: "类型归属",
      })),
    ];
    return { nodes, edges, defaultLayout: "force", spread: true };
  };

  const renderMode = (mode) => {
    if (unmountCurrent) { unmountCurrent(); unmountCurrent = null; }
    const spec = mode === "schema" || !hubData ? buildSchemaSpec() : buildHubSpec(hubData);
    unmountCurrent = mountKnowledgeGraph(panel, spec, {
      onNodeClick: (node) => {
        if (node.entityKind && node.entityId) onEntityClick(node.entityKind, node.entityId, panel);
      },
    });
  };
  registerCleanup(() => unmountCurrent?.());

  panel.querySelectorAll("[data-graph-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      panel.querySelectorAll("[data-graph-mode]").forEach((b) => b.setAttribute("aria-selected", String(b === btn)));
      renderMode(btn.dataset.graphMode);
    });
  });

  try {
    hubData = await apiJson("/api/viz/graph/overview?limit=20");
    if (panel.isConnected) renderMode(panel.querySelector('[data-graph-mode][aria-selected="true"]').dataset.graphMode);
  } catch {
    if (panel.isConnected) panel.querySelector('[data-graph-mode="schema"]').click();
  }
}

/* ---------- 1. Cleaning & 5D Quality View ---------- */
export function renderCleaningHtml(block, activeTable, genreLabel) {
  const c = block.cleaning;
  const tableKey = activeTable || "ratings";
  const scores = c.scores[tableKey] || c.scores.ratings;
  const rowChange = c.row_change[tableKey] || c.row_change.ratings;
  const disp = c.disposition[tableKey] || c.disposition.ratings;
  const samples = (block.samples || {})[tableKey] || [];

  const dims = ["accurate", "complete", "unique", "up_to_date", "consistent"];
  const validDims = dims.filter((d) => scores.raw?.[d] !== null && scores.raw?.[d] !== undefined);
  const radarHtml = renderRadarChart({
    axes: validDims.map((d) => ({ label: DIM_LABELS[d] })),
    series: [
      { name: "清洗前", color: "#94a3b8", fillOpacity: 0.14, dashed: true, values: validDims.map((d) => scores.raw[d]) },
      { name: "清洗后", color: SCI_PALETTE[0], fillOpacity: 0.22, values: validDims.map((d) => scores.clean[d]) },
    ],
    maxVal: 100,
    size: 260,
  });

  const barsHtml = dims.map((dim) => {
    const rawVal = scores.raw?.[dim];
    const cleanVal = scores.clean?.[dim];
    const delta = scores.delta?.[dim];
    if (rawVal === null || rawVal === undefined) {
      return `<div class="bar-row"><span>${DIM_LABELS[dim]}</span><span class="panel-meta">静态表不适用时效性</span><span class="num">-</span></div>`;
    }
    const deltaText = delta > 0 ? `+${fmt(delta, 2)}` : fmt(delta, 2);
    return `<div class="bar-row">
      <span>${DIM_LABELS[dim]}</span>
      <div class="paired-bars">
        <div class="bar-track" title="清洗前 ${fmt(rawVal, 2)}"><div class="bar-fill is-before" style="width:${Math.min(100, rawVal)}%"></div></div>
        <div class="bar-track" title="清洗后 ${fmt(cleanVal, 2)}"><div class="bar-fill" style="width:${Math.min(100, cleanVal)}%"></div></div>
      </div>
      <span class="num">${fmt(cleanVal, 2)} (${deltaText})</span>
    </div>`;
  }).join("");

  const flowBar = renderStackedBar([
    { label: "正常保留", value: disp.by_action.keep, color: SCI_PALETTE[1] },
    { label: "规则修复", value: disp.by_action.repair, color: SCI_PALETTE[0] },
    { label: "重复去重", value: disp.by_action.dedup, color: SCI_PALETTE[2] },
    { label: "异常隔离", value: disp.by_action.isolate, color: SCI_PALETTE[3] },
    { label: "登记留存", value: disp.by_action.log, color: SCI_PALETTE[4] },
  ]);

  const ruleRows = (disp.by_rule || []).map((r) => `
    <tr>
      <td><span class="code-inline">${esc(r.rule)}</span></td>
      <td>${esc(ACTION_LABELS[r.action] || r.action)}</td>
      <td>${esc(r.label)}</td>
      <td class="num">${fmt(r.count)}</td>
    </tr>
  `).join("");

  const anomalies = [...(disp.samples?.isolate || []), ...(disp.samples?.log || [])].slice(0, 6);
  const anomalyHtml = anomalies.length
    ? `<details class="evidence-box"><summary>查看代表性异常处置样例（${anomalies.length} 条）</summary>
        <ul>${anomalies.map((s) => `<li><strong>${esc(s.rule)} · ${esc(s.rule_label)}</strong>（${esc(ACTION_LABELS[s.action] || s.action)}）：<span class="code-inline">${esc(s.raw_record)}</span></li>`).join("")}</ul>
      </details>`
    : "";

  const sampleHeaders = tableKey === "ratings"
    ? ["用户", "电影", "评分", "时间戳"]
    : tableKey === "users"
      ? ["用户", "性别", "年龄段", "职业", "邮编"]
      : ["电影编号", "电影标题", "类型"];
  const sampleRows = samples.map((row) => {
    if (tableKey === "ratings") {
      return `<tr><td>${entityBtn("user", row.user_id, "#" + row.user_id)}</td><td>${entityBtn("movie", row.movie_id, "#" + row.movie_id)}</td><td class="num">${fmt(row.rating)}</td><td class="num">${fmt(row.timestamp)}</td></tr>`;
    }
    if (tableKey === "users") {
      return `<tr><td>${entityBtn("user", row.user_id, "#" + row.user_id)}</td><td>${esc(row.gender)}</td><td>${esc(row.age)}</td><td>${esc(row.occupation)}</td><td class="num">${esc(row.zip)}</td></tr>`;
    }
    return `<tr><td>${entityBtn("movie", row.movie_id, "#" + row.movie_id)}</td><td>${entityBtn("movie", row.movie_id, row.title)}</td><td>${(row.genres || []).map(genreLabel).join("、")}</td></tr>`;
  }).join("");

  return `
    <div class="panel">
      <div class="panel-head">
        <h3>五维数据质量评估</h3>
        <div class="segmented" role="tablist" aria-label="切换数据表">
          ${["ratings", "users", "movies"].map((t) => `
            <button type="button" role="tab" aria-selected="${tableKey === t}" data-clean-table="${t}">
              ${{ ratings: "评分表", users: "用户表", movies: "电影表" }[t]}
            </button>
          `).join("")}
        </div>
      </div>
      <div class="kpi-strip">
        <div class="kpi-cell"><span class="kpi-label">清洗前综合分</span><strong class="kpi-value">${fmt(scores.composite_raw, 2)}</strong></div>
        <div class="kpi-cell"><span class="kpi-label">清洗后综合分</span><strong class="kpi-value">${fmt(scores.composite_clean, 2)}</strong><span class="kpi-sub is-ok">+${fmt(scores.composite_clean - scores.composite_raw, 2)}</span></div>
        <div class="kpi-cell"><span class="kpi-label">原始记录数</span><strong class="kpi-value">${fmt(rowChange.raw)}</strong></div>
        <div class="kpi-cell"><span class="kpi-label">清洗保留数</span><strong class="kpi-value">${fmt(rowChange.clean)}</strong><span class="kpi-sub">移除或隔离 ${fmt(rowChange.removed)}</span></div>
      </div>
      <div class="split-2" style="margin-top:18px;align-items:center">
        <div>${radarHtml}</div>
        <div>
          <div class="chart-legend">
            <span><i style="background:#a8bbd1"></i>清洗前</span>
            <span><i style="background:var(--accent)"></i>清洗后</span>
          </div>
          <div class="bar-list">${barsHtml}</div>
        </div>
      </div>
      ${renderInsightStrip(buildCleaningInsight(tableKey, scores, disp, rowChange))}
    </div>

    <div class="panel">
      <div class="panel-head">
        <h3>Hadoop MapReduce 异常处置分布</h3>
        <span class="panel-meta">共 ${fmt(c.job_count)} 个清洗与校验批次</span>
      </div>
      ${flowBar}
      <div class="table-scroll" style="margin-top:14px">
        <table class="data-table">
          <thead><tr><th>规则</th><th>处置方式</th><th>规则说明</th><th class="num">命中记录数</th></tr></thead>
          <tbody>${ruleRows}</tbody>
        </table>
      </div>
      ${anomalyHtml}
    </div>

    ${samples.length ? `
    <div class="panel">
      <div class="panel-head"><h3>清洗后真实样例</h3><span class="panel-meta">前 ${samples.length} 条</span></div>
      <div class="table-scroll">
        <table class="data-table">
          <thead><tr>${sampleHeaders.map((h) => `<th>${esc(h)}</th>`).join("")}</tr></thead>
          <tbody>${sampleRows}</tbody>
        </table>
      </div>
    </div>` : ""}
  `;
}

/* ---------- 2. Classification (High-Rating Prediction) View ---------- */
export function renderClassificationHtml(block, genreLabel) {
  const first = block.results[0] || {};
  const validItems = block.results.filter((x) => x.status === "SUCCESS").map((item) => ({
    ...item,
    label: ALG_LABELS[item.algorithm] || item.algorithm,
  }));

  const rulerHtml = renderProbabilityRuler(validItems);
  const metricGroups = [
    { label: "ROC-AUC", values: validItems.map((x) => x.metrics?.roc_auc) },
    { label: "F1 分数", values: validItems.map((x) => x.metrics?.f1) },
    { label: "准确率", values: validItems.map((x) => x.metrics?.accuracy) },
    { label: "Log Loss (低优)", values: validItems.map((x) => x.metrics?.log_loss) },
  ];
  const metricChart = renderGroupedBarChart({
    groups: metricGroups,
    series: validItems.map((x, idx) => ({ name: x.label, color: SCI_PALETTE[idx % SCI_PALETTE.length] })),
    maxVal: 1,
    digits: 4,
  });

  const rows = block.results.map((item) => {
    const algName = ALG_LABELS[item.algorithm] || item.algorithm;
    if (item.status !== "SUCCESS") {
      return `<tr><td><strong>${esc(algName)}</strong></td><td colspan="5" style="color:var(--bad)">${esc(item.reason)}</td></tr>`;
    }
    const isHigh = item.result.predicted_class === 1;
    const prob = item.result.positive_probability;
    return `<tr>
      <td><strong>${esc(algName)}</strong></td>
      <td><span class="sem-status" data-tone="${isHigh ? "ok" : "warn"}">${isHigh ? "预测高分 (≥4)" : "预测低分 (<4)"}</span></td>
      <td class="num"><strong>${(prob * 100).toFixed(2)}%</strong></td>
      <td class="num">${fmt(item.metrics?.roc_auc, 4)}</td>
      <td class="num">${fmt(item.metrics?.f1, 4)}</td>
      <td class="num">${fmt(item.metrics?.log_loss, 4)}</td>
    </tr>`;
  }).join("");

  const agreeText = block.comparison
    ? (block.comparison.same_prediction
      ? `双模型结论一致 · 概率差 ${(block.comparison.probability_diff * 100).toFixed(2)}%`
      : `双模型结论存在分歧 · 概率差 ${(block.comparison.probability_diff * 100).toFixed(2)}%`)
    : "";

  const ctx = first.feature_context;
  const ctxMeta = ctx
    ? ` · 用户训练评分 ${fmt(ctx.user_rating_count)} 条${ctx.user_mean_rating ? `（均分 ${fmt(ctx.user_mean_rating, 2)}）` : ""} · 电影被评 ${fmt(ctx.movie_rating_count)} 次${ctx.movie_mean_rating ? `（均分 ${fmt(ctx.movie_mean_rating, 2)}）` : ""}`
    : "";

  return `
    ${first.user_id && first.movie_id ? `
    <div class="panel">
      <div class="panel-head" style="margin-bottom:0">
        <h3>预测对象：${entityBtn("user", first.user_id, "用户 #" + first.user_id)} × ${entityBtn("movie", first.movie_id, (first.movie_title || "电影 #" + first.movie_id) + " (#" + first.movie_id + ")")}</h3>
        <span class="panel-meta">${(first.movie_genres || []).map(genreLabel).join(" · ")}${agreeText ? " · " + agreeText : ""}${ctxMeta}</span>
      </div>
      ${renderInsightStrip(buildClassificationInsight(block))}
    </div>` : ""}

    <div class="split-2">
      <div class="panel">
        <div class="panel-head">
          <h3>双模型高分概率与决策阈值</h3>
          <span class="panel-meta">判定阈值 50.0%</span>
        </div>
        ${rulerHtml}
      </div>

      <div class="panel">
        <div class="panel-head">
          <h3>测试期分类性能四维对照</h3>
          <span class="panel-meta">严格按训练截止时间切分</span>
        </div>
        ${metricChart}
      </div>
    </div>

    <div class="panel">
      <div class="panel-head"><h3>分类预测与离线测试明细</h3></div>
      <div class="table-scroll">
        <table class="data-table">
          <thead><tr><th>分类模型</th><th>预测结论</th><th class="num">高分概率</th><th class="num">${metricTip("roc_auc", "测试 ROC-AUC")}</th><th class="num">${metricTip("f1", "测试 F1")}</th><th class="num">${metricTip("log_loss", "Log Loss")}</th></tr></thead>
          <tbody>${rows}</tbody>
        </table>
      </div>
    </div>
  `;
}

/* ---------- 3. Clustering View ---------- */
export function renderClusteringHtml(block) {
  const byAlg = {};
  for (const item of block.results) {
    byAlg[item.algorithm] = byAlg[item.algorithm] || [];
    byAlg[item.algorithm].push(item);
  }
  const algKeys = Object.keys(byAlg);

  const tables = Object.entries(byAlg).map(([alg, items]) => {
    const m = items.find((x) => x.status === "SUCCESS")?.metrics;
    const rows = items.map((item) => {
      if (item.status !== "SUCCESS") {
        return `<tr><td>${entityBtn("user", item.user_id, "#" + item.user_id)}</td><td colspan="2" style="color:var(--bad)">${esc(item.reason)}</td></tr>`;
      }
      const r = item.result;
      return `<tr>
        <td>${entityBtn("user", item.user_id, "#" + item.user_id)}</td>
        <td>
          <span class="sem-status" data-tone="${r.is_noise ? "warn" : "ok"}">${r.is_noise ? "离群噪声点" : "群体 " + r.cluster_id}</span>
          <div class="panel-meta" style="margin-top:2px">${esc(r.display_name || r.summary)}</div>
        </td>
        <td class="num">${fmt(r.profile?.training_rating_count)} 条</td>
      </tr>`;
    }).join("");
    return `
      <div class="panel">
        <div class="panel-head">
          <h3>${esc(ALG_LABELS[alg] || alg)}</h3>
          ${m ? `<span class="panel-meta">群体 ${fmt(m.cluster_count)} · ${metricTip("silhouette", "轮廓系数")} ${fmt(m.silhouette, 4)} · ${metricTip("noise_ratio", "噪声")} ${fmt(m.noise_ratio * 100, 1)}%</span>` : ""}
        </div>
        <div class="table-scroll">
          <table class="data-table">
            <thead><tr><th>用户</th><th>群体归属与偏好特征</th><th class="num">训练期评分</th></tr></thead>
            <tbody>${rows}</tbody>
          </table>
        </div>
      </div>
    `;
  }).join("");

  return `
    <div class="panel" id="cluster-viz-panel">
      <div class="panel-head">
        <h3>全量用户偏好投影与目标用户锚点定位</h3>
        ${algKeys.length > 1 ? `
        <div class="segmented" role="tablist" aria-label="切换聚类算法视图">
          ${algKeys.map((k, idx) => `<button type="button" role="tab" aria-selected="${idx === 0}" data-cluster-alg="${esc(k)}">${esc(ALG_LABELS[k] || k)}</button>`).join("")}
        </div>` : ""}
      </div>
      <div class="split-wide">
        <div class="scatter-wrap" id="cluster-scatter-wrap">
          <div class="scatter-stage">
            <canvas class="scatter-canvas"></canvas>
            <div class="scatter-tooltip" hidden></div>
          </div>
          <div class="scatter-legend"></div>
        </div>
        <div id="cluster-side-charts">
          <div class="loading-state">正在加载全量群体分布与用户画像...</div>
        </div>
      </div>
      ${renderInsightStrip(buildClusteringInsight(block))}
    </div>

    <div class="split-2">${tables}</div>
  `;
}

export async function mountClusteringInteractive(block, { onEntityClick, registerCleanup }) {
  const panel = document.getElementById("cluster-viz-panel");
  const scatterWrap = document.getElementById("cluster-scatter-wrap");
  const sideEl = document.getElementById("cluster-side-charts");
  if (!panel || !scatterWrap || !sideEl) return;

  const userIds = block.requested_user_ids || [...new Set(block.results.map((r) => r.user_id).filter(Boolean))];
  const algKeys = [...new Set(block.results.map((r) => r.algorithm))];
  let unmountScatter = null;

  const loadAlg = async (alg) => {
    try {
      const qs = new URLSearchParams({ algorithm: alg });
      if (userIds.length) qs.set("user_ids", userIds.join(","));
      const data = await apiJson(`/api/viz/analytics/clustering?${qs.toString()}`);
      if (unmountScatter) { unmountScatter(); unmountScatter = null; }
      unmountScatter = mountScatterCanvas(scatterWrap, data, {
        onUserClick: (uid) => onEntityClick("user", String(uid), scatterWrap),
      });
      registerCleanup(() => { if (unmountScatter) unmountScatter(); });

      // Right side: User Genre Profile Radar (if profile exists) + Cluster Size Distribution Bar Chart
      const prof = (data.user_profiles || [])[0];
      const radarSection = prof && prof.axes?.length >= 3
        ? `<div>
            <div class="panel-head" style="margin-bottom:6px">
              <h3>用户 #${prof.user_id} 类型偏好轮廓</h3>
              <span class="panel-meta">训练评分 ${fmt(prof.rating_count)} 条</span>
            </div>
            ${renderRadarChart({
              axes: prof.axes.map((a) => ({ label: a.label })),
              series: [{ name: `用户 #${prof.user_id}`, color: SCI_PALETTE[0], fillOpacity: 0.24, values: prof.axes.map((a) => a.score) }],
              maxVal: Math.max(...prof.axes.map((a) => a.score), 0.5),
              size: 230,
            })}
          </div>`
        : "";

      const sizeBar = renderGroupedBarChart({
        groups: (data.groups || []).map((g) => ({
          label: g.label,
          values: [g.count],
          display: [`${fmt(g.count)} 人`],
        })),
        series: [{ name: "群体人数", color: SCI_PALETTE[1] }],
        digits: 0,
      });

      sideEl.innerHTML = `
        ${radarSection}
        <div style="${radarSection ? "margin-top:12px;padding-top:12px;border-top:1px solid var(--line)" : ""}">
          <div class="panel-head" style="margin-bottom:6px"><h3>全量群体规模分布</h3><span class="panel-meta">合格用户 ${fmt(data.total_users)} 人</span></div>
          ${sizeBar}
        </div>
      `;
    } catch (err) {
      sideEl.innerHTML = `<div class="alert-strip" data-tone="bad">${esc(err.message)}</div>`;
    }
  };

  panel.querySelectorAll("[data-cluster-alg]").forEach((btn) => {
    btn.addEventListener("click", () => {
      panel.querySelectorAll("[data-cluster-alg]").forEach((b) => b.setAttribute("aria-selected", String(b === btn)));
      loadAlg(btn.dataset.clusterAlg);
    });
  });

  if (algKeys[0]) loadAlg(algKeys[0]);
}

/* ---------- 4. Dimensionality Reduction View ---------- */
export function renderReductionHtml(block) {
  const valid = block.results.filter((x) => x.status === "SUCCESS");
  const scatterCards = block.results.map((item) => {
    const algName = ALG_LABELS[item.algorithm] || item.algorithm;
    if (item.status !== "SUCCESS") {
      return `<div class="panel"><h3>${esc(algName)}</h3><div class="alert-strip" data-tone="bad" style="margin-top:10px">${esc(item.reason)}</div></div>`;
    }
    const r = item.result;
    return `
      <div class="panel">
        <div class="panel-head">
          <h3>${esc(algName)} 二维特征空间投影</h3>
          <span class="panel-meta">${fmt(r.original_dimensions)} 维 → ${fmt(r.reduced_dimensions)} 维 · ${fmt(r.user_count)} 人</span>
        </div>
        <div class="scatter-wrap" data-reduction-alg="${esc(item.algorithm)}">
          <div class="scatter-stage">
            <canvas class="scatter-canvas"></canvas>
            <div class="scatter-tooltip" hidden></div>
          </div>
          <div class="scatter-legend"></div>
        </div>
        <dl class="kv-grid" style="margin-top:14px">
          <dt>${metricTip("explained_variance", "解释方差比例")}</dt><dd class="num"><strong>${fmt(r.explained_variance, 4)}</strong></dd>
          <dt>${metricTip("reconstruction_rmse", "重构误差 RMSE")}</dt><dd class="num">${fmt(r.reconstruction_rmse, 4)}</dd>
          <dt>${metricTip("silhouette", "降维前后轮廓系数")}</dt><dd class="num">${fmt(r.clustering_comparison?.before?.silhouette, 4)} → ${fmt(r.clustering_comparison?.after?.silhouette, 4)}</dd>
          <dt>${metricTip("ari", "聚类一致 ARI")} / ${metricTip("nmi", "NMI")}</dt><dd class="num">${fmt(r.clustering_comparison?.ari, 4)} / ${fmt(r.clustering_comparison?.nmi, 4)}</dd>
        </dl>
      </div>
    `;
  }).join("");

  const cmpChart = valid.length
    ? renderGroupedBarChart({
        groups: [
          { label: "解释方差比例", values: valid.map((x) => x.result.explained_variance) },
          { label: "降维后轮廓系数", values: valid.map((x) => x.result.clustering_comparison?.after?.silhouette) },
          { label: "聚类一致性 ARI", values: valid.map((x) => x.result.clustering_comparison?.ari) },
          { label: "互信息 NMI", values: valid.map((x) => x.result.clustering_comparison?.nmi) },
        ],
        series: valid.map((x, idx) => ({ name: ALG_LABELS[x.algorithm] || x.algorithm, color: SCI_PALETTE[idx % SCI_PALETTE.length] })),
        maxVal: 1,
        digits: 4,
      })
    : "";

  return `
    <div class="split-2">${scatterCards}</div>
    ${cmpChart ? `
    <div class="panel">
      <div class="panel-head"><h3>降维保真度与聚类一致性横向对照</h3></div>
      ${cmpChart}
      ${renderInsightStrip(buildReductionInsight(block))}
    </div>` : ""}
  `;
}

export async function mountReductionInteractive(record, block, { onEntityClick, registerCleanup }) {
  const wraps = document.querySelectorAll("[data-reduction-alg]");
  for (const wrap of wraps) {
    const alg = wrap.dataset.reductionAlg;
    try {
      const data = await apiJson(`/api/viz/analytics/reduction/${encodeURIComponent(record.run_id)}/${encodeURIComponent(alg)}`);
      const unmount = mountScatterCanvas(wrap, data, {
        onUserClick: (uid) => onEntityClick("user", String(uid), wrap),
      });
      registerCleanup(unmount);
    } catch {
      // Fallback to static SVG if JSON unavailable
      const fallbackUrl = block.plot_urls?.[alg];
      if (fallbackUrl) {
        wrap.innerHTML = `<img style="width:100%;display:block" src="${esc(fallbackUrl)}" alt="${esc(alg)} 投影图">`;
      }
    }
  }
}

/* ---------- 5. Recommendation View + Explainable Heterogeneous Knowledge Graph ---------- */
export function renderRecommendHtml(block, genreLabel) {
  const validAlgs = block.results.filter((x) => x.status === "SUCCESS");
  const overlap = block.comparison?.top_k_overlap;

  const cols = block.results.map((item) => {
    const algName = ALG_LABELS[item.algorithm] || item.algorithm;
    if (item.status !== "SUCCESS") {
      return `<div class="panel"><h3>${esc(algName)}</h3><div class="alert-strip" data-tone="bad" style="margin-top:10px">${esc(item.reason)}</div></div>`;
    }
    const rows = (item.movies || []).map((m, idx) => {
      const evItems = (m.evidence || []).map((ev) => {
        const witnesses = (ev.co_rating_witnesses || []).length
          ? `；共同高分用户：${ev.co_rating_witnesses.map((w) => `#${w.user_id} (${w.history_movie_rating}分/${w.candidate_movie_rating}分)`).join("、")}`
          : "";
        const shared = (ev.shared_genres || []).length ? `；共享类型：${ev.shared_genres.map(genreLabel).join("、")}` : "";
        return `<li>历史评分：用户 #${ev.user_id} 给「${esc(ev.history_movie.title)}」评分 ${ev.rating} 分${esc(shared)}${esc(witnesses)}</li>`;
      }).join("");
      return `<tr>
        <td class="num">${idx + 1}</td>
        <td>
          ${entityBtn("movie", m.movie_id, m.title)} <span class="panel-meta">#${m.movie_id} · ${(m.genres || []).map(genreLabel).join("、")}</span>
          <details class="evidence-box"><summary>图谱推理路径（${(m.evidence || []).length} 条）</summary><ul>${evItems}</ul></details>
        </td>
        <td class="num"><strong>${fmt(m.score, 4)}</strong></td>
      </tr>`;
    }).join("");
    const shortfall = item.candidate_shortfall > 0
      ? `<div class="alert-strip" data-tone="warn" style="margin-bottom:10px">满足过滤条件的候选电影少于请求数量（差 ${item.candidate_shortfall} 部）。</div>`
      : "";
    return `
      <div class="panel">
        <div class="panel-head">
          <h3>${esc(algName)}</h3>
          <span class="panel-meta">${item.evaluation ? `${metricTip("ndcg_at_k", "测试 NDCG@10")} ${fmt(item.evaluation.ndcg_at_k, 4)} · ` : ""}耗时 ${fmt(item.elapsed_seconds, 3)} 秒</span>
        </div>
        ${shortfall}
        <div class="table-scroll">
          <table class="data-table">
            <thead><tr><th class="num">序</th><th>推荐电影与可核验路径</th><th class="num">推荐分</th></tr></thead>
            <tbody>${rows}</tbody>
          </table>
        </div>
      </div>
    `;
  }).join("");

  const recInsight = buildRecommendInsight(block);
  return `
    ${validAlgs.length ? graphPanelShell({
      id: "recommend-kg-panel",
      title: `可解释推荐推理知识图谱${overlap !== undefined ? `（双算法重合 ${overlap} 部）` : ""}`,
      toggles: validAlgs.map((x) => ({ key: x.algorithm, label: ALG_LABELS[x.algorithm] || x.algorithm })),
      defaultLayout: "force",
    }) : ""}
    ${recInsight ? `<div class="panel panel-insight-only">${renderInsightStrip(recInsight)}</div>` : ""}
    <div class="split-2">${cols}</div>
  `;
}

export function mountRecommendInteractive(block, { genreLabel, onEntityClick, registerCleanup }) {
  const panel = document.getElementById("recommend-kg-panel");
  if (!panel) return;
  const validAlgs = block.results.filter((x) => x.status === "SUCCESS");
  let unmountCurrent = null;

  const buildSpec = (item) => {
    const nodeMap = new Map();
    const edgeSet = new Set();
    const edges = [];

    const addNode = (node) => {
      if (!nodeMap.has(node.id)) nodeMap.set(node.id, node);
    };
    const addEdge = (source, target, type, weight, label) => {
      const k = `${source}->${target}:${type}`;
      if (!edgeSet.has(k)) {
        edgeSet.add(k);
        edges.push({ source, target, type, weight, label });
      }
    };

    const movies = (item.movies || []).slice(0, 8);
    const maxScore = Math.max(...movies.map((m) => m.score || 1e-6), 1e-6);

    for (const m of movies) {
      const cid = `cand:${m.movie_id}`;
      addNode({
        id: cid,
        label: m.title,
        type: "candidate",
        radius: 8 + Math.round(((m.score || 0) / maxScore) * 6),
        entityKind: "movie",
        entityId: String(m.movie_id),
        meta: `推荐电影 #${m.movie_id} · 推荐分 ${fmt(m.score, 4)} · ${(m.genres || []).map(genreLabel).join("、")}`,
      });

      for (const ev of (m.evidence || []).slice(0, 2)) {
        const uid = `u:${ev.user_id}`;
        addNode({
          id: uid,
          label: `用户 #${ev.user_id}`,
          type: "user",
          radius: 14,
          entityKind: "user",
          entityId: String(ev.user_id),
          meta: "目标推荐用户（点击查跨层档案）",
        });

        const hm = ev.history_movie;
        const hid = `hist:${hm.movie_id}`;
        addNode({
          id: hid,
          label: hm.title,
          type: "history",
          radius: 10,
          entityKind: "movie",
          entityId: String(hm.movie_id),
          meta: `历史高分电影 #${hm.movie_id} · 用户评分 ${ev.rating} 分`,
        });

        addEdge(uid, hid, "RATED", ev.rating / 5, `评分 ${ev.rating}★`);

        if ((ev.co_rating_witnesses || []).length) {
          addEdge(hid, cid, "CO_RATED", ev.co_rating_similarity || 0.7, `协同相似度 ${fmt(ev.co_rating_similarity, 3)}`);
          const w = ev.co_rating_witnesses[0];
          const wid = `wit:${w.user_id}`;
          addNode({
            id: wid,
            label: `见证 #${w.user_id}`,
            type: "witness",
            radius: 7.5,
            entityKind: "user",
            entityId: String(w.user_id),
            meta: `共同高分用户 #${w.user_id}（历史片 ${w.history_movie_rating}★ / 候选片 ${w.candidate_movie_rating}★）`,
          });
          addEdge(wid, hid, "RATED", 0.5, `${w.history_movie_rating}★`);
          addEdge(wid, cid, "RATED", 0.5, `${w.candidate_movie_rating}★`);
        } else if ((ev.shared_genres || []).length) {
          for (const g of ev.shared_genres.slice(0, 2)) {
            const gid = `g:${g}`;
            addNode({
              id: gid,
              label: genreLabel(g),
              type: "genre",
              radius: 10,
              entityKind: "genre",
              entityId: g,
              meta: `共享电影类型：${genreLabel(g)}`,
            });
            addEdge(hid, gid, "IN_GENRE", 0.5, "共享类型");
            addEdge(gid, cid, "IN_GENRE", 0.6, "类型匹配");
          }
        } else {
          addEdge(hid, cid, "SIMILARITY", 0.65, "图谱关联");
        }
      }
    }

    return { nodes: [...nodeMap.values()], edges, defaultLayout: "force" };
  };

  const renderAlg = (algKey) => {
    const item = validAlgs.find((x) => x.algorithm === algKey) || validAlgs[0];
    if (!item) return;
    if (unmountCurrent) { unmountCurrent(); unmountCurrent = null; }
    unmountCurrent = mountKnowledgeGraph(panel, buildSpec(item), {
      onNodeClick: (node) => {
        if (node.entityKind && node.entityId) onEntityClick(node.entityKind, node.entityId, panel);
      },
    });
    registerCleanup(() => { if (unmountCurrent) unmountCurrent(); });
  };

  panel.querySelectorAll("[data-graph-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      panel.querySelectorAll("[data-graph-mode]").forEach((b) => b.setAttribute("aria-selected", String(b === btn)));
      renderAlg(btn.dataset.graphMode);
    });
  });

  if (validAlgs[0]) renderAlg(validAlgs[0].algorithm);
}

/* ---------- 6. Community Discovery View ---------- */
export function renderCommunityHtml(block) {
  const validAlgs = block.results.filter((x) => x.status === "SUCCESS");
  const primary = validAlgs[0];

  const sizeChart = primary
    ? renderGroupedBarChart({
        groups: (primary.communities || []).slice(0, 14).map((g) => ({
          label: `社区 ${g.community_id}${g.community_id === primary.selected_community ? " ★" : ""}`,
          values: [g.movie_count],
          display: [`${fmt(g.movie_count)} 部 / ${fmt(g.internal_edges)} 边`],
        })),
        series: [{ name: `${ALG_LABELS[primary.algorithm]} 社区规模`, color: SCI_PALETTE[0] }],
        digits: 0,
      })
    : "";

  const cols = block.results.map((item) => {
    const algName = ALG_LABELS[item.algorithm] || item.algorithm;
    if (item.status !== "SUCCESS") {
      return `<div class="panel"><h3>${esc(algName)}</h3><div class="alert-strip" data-tone="bad" style="margin-top:10px">${esc(item.reason)}</div></div>`;
    }
    const rows = (item.communities || []).map((g) => {
      const isSel = g.community_id === item.selected_community;
      const reps = (g.representatives || []).map((m) => entityBtn("movie", m.movie_id, m.title)).join("、");
      return `<tr class="${isSel ? "is-selected" : ""}">
        <td class="num"><strong>${g.community_id}${isSel ? " ★" : ""}</strong></td>
        <td>${reps}</td>
        <td class="num">${fmt(g.movie_count)} 部 / ${fmt(g.internal_edges)} 边</td>
      </tr>`;
    }).join("");
    return `
      <div class="panel">
        <div class="panel-head">
          <h3>${esc(algName)}</h3>
          <span class="panel-meta">${metricTip("modularity", "模块度 Q")} ${fmt(item.metrics?.modularity, 4)} · ${fmt(item.metrics?.community_count)} 个社区 · 耗时 ${fmt(item.metrics?.elapsed_seconds, 3)} 秒</span>
        </div>
        <div class="table-scroll">
          <table class="data-table">
            <thead><tr><th class="num">社区</th><th>核心代表电影</th><th class="num">规模与内部边</th></tr></thead>
            <tbody>${rows}</tbody>
          </table>
        </div>
      </div>
    `;
  }).join("");

  const comInsight = buildCommunityInsight(block);
  return `
    ${validAlgs.length ? graphPanelShell({
      id: "community-kg-panel",
      title: `社区代表性子图拓扑（当前聚焦社区 ${primary?.selected_community ?? "-"}）`,
      toggles: validAlgs.map((x) => ({ key: x.algorithm, label: `${ALG_LABELS[x.algorithm] || x.algorithm} (Q=${fmt(x.metrics?.modularity, 3)})` })),
      defaultLayout: "force",
    }) : ""}

    ${sizeChart ? `
    <div class="panel">
      <div class="panel-head">
        <h3>社区节点规模与内聚边分布</h3>
        <span class="panel-meta">★ 标示当前聚焦电影所在社区</span>
      </div>
      ${sizeChart}
      ${renderInsightStrip(comInsight)}
    </div>` : (comInsight ? `<div class="panel panel-insight-only">${renderInsightStrip(comInsight)}</div>` : "")}

    <div class="split-2">${cols}</div>
  `;
}

export function mountCommunityInteractive(block, { genreLabel, onEntityClick, registerCleanup }) {
  const panel = document.getElementById("community-kg-panel");
  if (!panel) return;
  const validAlgs = block.results.filter((x) => x.status === "SUCCESS");
  let unmountCurrent = null;

  const renderAlg = (algKey) => {
    const item = validAlgs.find((x) => x.algorithm === algKey) || validAlgs[0];
    if (!item || !item.subgraph) return;
    if (unmountCurrent) { unmountCurrent(); unmountCurrent = null; }
    const sg = item.subgraph;
    const degMap = new Map();
    for (const e of sg.edges || []) {
      degMap.set(e.source, (degMap.get(e.source) || 0) + e.weight);
      degMap.set(e.target, (degMap.get(e.target) || 0) + e.weight);
    }
    const maxDeg = Math.max(...degMap.values(), 1);
    const nodes = (sg.nodes || []).map((n, idx) => ({
      id: `m:${n.movie_id}`,
      label: n.title,
      type: idx === 0 ? "seed" : "movie",
      radius: idx === 0 ? 14 : 8 + Math.round(((degMap.get(n.movie_id) || 0) / maxDeg) * 5),
      entityKind: "movie",
      entityId: String(n.movie_id),
      meta: `电影 #${n.movie_id} · 社区 ${item.selected_community} · ${(n.genres || []).map(genreLabel).join("、")}`,
    }));
    const edges = (sg.edges || []).map((e) => ({
      source: `m:${e.source}`,
      target: `m:${e.target}`,
      type: "SIMILARITY",
      weight: e.weight,
      label: `相似度 ${fmt(e.weight, 3)}`,
    }));

    unmountCurrent = mountKnowledgeGraph(panel, { nodes, edges, defaultLayout: "force" }, {
      onNodeClick: (node) => {
        if (node.entityKind && node.entityId) onEntityClick(node.entityKind, node.entityId, panel);
      },
    });
    registerCleanup(() => { if (unmountCurrent) unmountCurrent(); });
  };

  panel.querySelectorAll("[data-graph-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      panel.querySelectorAll("[data-graph-mode]").forEach((b) => b.setAttribute("aria-selected", String(b === btn)));
      renderAlg(btn.dataset.graphMode);
    });
  });

  if (validAlgs[0]) renderAlg(validAlgs[0].algorithm);
}

/* ---------- 7. Link Analysis View + Seed Propagation Knowledge Graph ---------- */
export function renderLinkHtml(block) {
  const validAlgs = block.results.filter((x) => x.status === "SUCCESS");
  const overlap = block.comparison?.top_k_overlap;
  const seedText = block.seed ? `起始种子：${block.seed.label}` : "";

  const cols = block.results.map((item) => {
    const algName = ALG_LABELS[item.algorithm] || item.algorithm;
    if (item.status !== "SUCCESS") {
      return `<div class="panel"><h3>${esc(algName)}</h3><div class="alert-strip" data-tone="bad" style="margin-top:10px">${esc(item.reason)}</div></div>`;
    }
    const maxScore = Math.max(...(item.movies || []).map((m) => m.score), 1e-9);
    const rows = (item.movies || []).map((m, idx) => `
      <tr>
        <td class="num">${idx + 1}</td>
        <td>
          ${entityBtn("movie", m.movie_id, m.title)} <span class="panel-meta">#${m.movie_id}</span>
          <div class="bar-track" style="margin-top:5px;height:5px"><div class="bar-fill" style="width:${Math.max(4, (m.score / maxScore) * 100)}%"></div></div>
        </td>
        <td class="num"><strong>${fmt(m.score, 6)}</strong></td>
      </tr>
    `).join("");
    return `
      <div class="panel">
        <div class="panel-head">
          <h3>${esc(algName)}</h3>
          <span class="panel-meta">${esc(item.score_explanation)} · 耗时 ${fmt(item.elapsed_seconds, 3)} 秒</span>
        </div>
        <div class="table-scroll">
          <table class="data-table">
            <thead><tr><th class="num">序</th><th>关联电影节点</th><th class="num">${metricTip("probability_mass", "游走访问概率")}</th></tr></thead>
            <tbody>${rows}</tbody>
          </table>
        </div>
      </div>
    `;
  }).join("");

  const linkInsight = buildLinkInsight(block);
  return `
    ${validAlgs.length ? graphPanelShell({
      id: "link-kg-panel",
      title: `链接分析图谱传播拓扑${seedText ? " · " + seedText : ""}${overlap !== undefined ? `（双算法重合 ${overlap} 部）` : ""}`,
      toggles: validAlgs.map((x) => ({ key: x.algorithm, label: ALG_LABELS[x.algorithm] || x.algorithm })),
      defaultLayout: "radial",
    }) : ""}
    ${linkInsight ? `<div class="panel panel-insight-only">${renderInsightStrip(linkInsight)}</div>` : ""}
    <div class="split-2">${cols}</div>
  `;
}

export async function mountLinkInteractive(block, { genreLabel, onEntityClick, registerCleanup }) {
  const panel = document.getElementById("link-kg-panel");
  if (!panel) return;
  const validAlgs = block.results.filter((x) => x.status === "SUCCESS");
  const seed = block.seed;
  let unmountCurrent = null;

  const renderAlg = async (algKey) => {
    const item = validAlgs.find((x) => x.algorithm === algKey) || validAlgs[0];
    if (!item) return;
    const movies = item.movies || [];
    const ids = movies.map((m) => m.movie_id);
    const seedMovieId = seed?.kind === "movie" ? seed.id : null;

    let sgEdges = [];
    try {
      const qs = new URLSearchParams({ movie_ids: ids.join(",") });
      if (seedMovieId) qs.set("seed_movie_id", String(seedMovieId));
      const sg = await apiJson(`/api/viz/graph/subgraph?${qs.toString()}`);
      sgEdges = sg.edges || [];
    } catch {
      sgEdges = [];
    }

    const maxScore = Math.max(...movies.map((m) => m.score), 1e-9);
    const nodes = [];
    const edges = [];

    if (seed && seed.kind !== "global") {
      nodes.push({
        id: "seed:root",
        label: seed.label,
        type: seed.kind === "user" ? "user" : seed.kind === "genre" ? "genre" : "seed",
        radius: 15,
        entityKind: seed.kind,
        entityId: String(seed.id),
        meta: `链接分析起始种子`,
      });
    }

    for (const m of movies) {
      const nid = seedMovieId && m.movie_id === seedMovieId ? "seed:root" : `m:${m.movie_id}`;
      if (nid === "seed:root") continue;
      nodes.push({
        id: nid,
        label: m.title,
        type: "ranked",
        radius: 8 + Math.round((m.score / maxScore) * 8),
        entityKind: "movie",
        entityId: String(m.movie_id),
        meta: `电影 #${m.movie_id} · 访问概率 ${fmt(m.score, 6)} · ${(m.genres || []).map(genreLabel).join("、")}`,
      });
      if (seed && seed.kind !== "global") {
        edges.push({
          source: "seed:root",
          target: nid,
          type: "PROPAGATE",
          weight: Math.max(0.25, m.score / maxScore),
          label: `概率 ${fmt(m.score, 4)}`,
        });
      }
    }

    const mapId = (mid) => (seedMovieId && mid === seedMovieId ? "seed:root" : `m:${mid}`);
    for (const e of sgEdges) {
      edges.push({
        source: mapId(e.source),
        target: mapId(e.target),
        type: "SIMILARITY",
        weight: e.weight,
        label: `投影权 ${fmt(e.weight, 3)}`,
      });
    }

    if (unmountCurrent) { unmountCurrent(); unmountCurrent = null; }
    unmountCurrent = mountKnowledgeGraph(panel, { nodes, edges, defaultLayout: "radial" }, {
      onNodeClick: (node) => {
        if (node.entityKind && node.entityId) onEntityClick(node.entityKind, node.entityId, panel);
      },
    });
    registerCleanup(() => { if (unmountCurrent) unmountCurrent(); });
  };

  panel.querySelectorAll("[data-graph-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      panel.querySelectorAll("[data-graph-mode]").forEach((b) => b.setAttribute("aria-selected", String(b === btn)));
      renderAlg(btn.dataset.graphMode);
    });
  });

  if (validAlgs[0]) renderAlg(validAlgs[0].algorithm);
}

/* ---------- Algorithm Mechanism & Comparison View ---------- */
export function renderCompareHtml(block, genreLabel) {
  if (block.task === "cleaning") {
    const guide = getAlgorithmGuide("cleaning", "hadoop_clean");
    const rows = ["ratings", "users", "movies"].map((t) => {
      const s = block.cleaning.scores[t];
      const rc = block.cleaning.row_change[t];
      return `<tr>
        <td><strong>${{ ratings: "评分表", users: "用户表", movies: "电影表" }[t]}</strong></td>
        <td class="num">${fmt(s.composite_raw, 2)}</td>
        <td class="num">${fmt(s.composite_clean, 2)}</td>
        <td class="num" style="color:var(--ok);font-weight:600">+${fmt(s.composite_clean - s.composite_raw, 2)}</td>
        <td class="num">${fmt(rc.raw)} → ${fmt(rc.clean)}</td>
      </tr>`;
    }).join("");
    return `
      ${guide ? `
      <div class="panel mechanism-card">
        <div class="panel-head"><h3>数据清洗与五维评估</h3><span class="panel-meta">Hadoop MapReduce</span></div>
        <p class="mechanism-prose">${esc(guide.summary)}</p>
        <p class="mechanism-sub">${esc(guide.tradeoff)}</p>
      </div>` : ""}
      <div class="panel">
        <div class="panel-head"><h3>清洗前后三表质量与记录规模对照</h3></div>
        <div class="table-scroll">
          <table class="data-table">
            <thead><tr><th>数据表</th><th class="num">清洗前综合分</th><th class="num">清洗后综合分</th><th class="num">质量提升</th><th class="num">有效行数变化</th></tr></thead>
            <tbody>${rows}</tbody>
          </table>
        </div>
      </div>
    `;
  }

  const byAlg = new Map();
  for (const item of block.results || []) {
    if (!byAlg.has(item.algorithm)) byAlg.set(item.algorithm, item);
  }
  const items = [...byAlg.values()];

  const IMPORTANT_PARAMS = new Set([
    "C", "max_iter", "max_depth", "min_samples_leaf", "criterion",
    "n_clusters", "eps", "min_samples",
    "n_components", "information_threshold",
    "count", "exclude_genres", "neighbors",
    "communities", "damping", "iterations", "steps",
  ]);
  const PARAM_NAMES = {
    C: "正则系数 C",
    max_iter: "最大迭代",
    max_depth: "最大树深",
    min_samples_leaf: "叶节点最小样本",
    criterion: "分裂准则",
    n_clusters: "聚类数 k",
    eps: "邻域半径 eps",
    min_samples: "核心点最小邻居",
    n_components: "目标维数",
    information_threshold: "信息保留阈值",
  };

  const mechanismCards = items.map((item) => {
    const algName = ALG_LABELS[item.algorithm] || item.algorithm;
    const guide = getAlgorithmGuide(block.task, item.algorithm);
    const activeParams = Object.entries(item.parameters || {})
      .filter(([k, v]) => IMPORTANT_PARAMS.has(k) && v !== null && v !== undefined && (!Array.isArray(v) || v.length))
      .map(([k, v]) => {
        const label = PARAM_NAMES[k] || METRIC_LABELS[k] || k;
        const valText = k === "exclude_genres" && Array.isArray(v)
          ? v.map((g) => (typeof genreLabel === "function" ? genreLabel(g) : g)).join("、")
          : Array.isArray(v) ? v.join("、") : fmt(v, 4);
        return `${label} = ${valText}`;
      })
      .join(" · ");
    return `
      <div class="panel mechanism-card">
        <div class="panel-head">
          <h3>${esc(algName)}</h3>
          <span class="sem-status" data-tone="${statusTone(item.status)}">${esc(STATE_LABELS[item.status] || item.status)}</span>
        </div>
        ${guide ? `<p class="mechanism-prose">${esc(guide.summary)}</p>` : ""}
        ${activeParams ? `<div class="param-strip"><span class="param-strip-k">本次生效参数</span><span class="num">${esc(activeParams)}</span></div>` : ""}
        ${guide ? `<p class="mechanism-sub">${esc(guide.paramNote)} ${esc(guide.tradeoff)}</p>` : ""}
      </div>
    `;
  }).join("");

  // Build structured metric columns dynamically based on present numeric metrics
  const metricOrderByTask = {
    classification: ["roc_auc", "f1", "accuracy", "log_loss"],
    clustering: ["cluster_count", "silhouette", "noise_ratio"],
    reduction: ["explained_variance", "reconstruction_rmse", "ari", "nmi"],
    recommend: ["ndcg_at_k", "recall_at_k", "coverage"],
    community: ["modularity", "community_count", "held_out_agreement_above_baseline"],
    link: ["held_out_colike_recall_at_k", "probability_mass", "ranked_nodes"],
  };

  const extractMetrics = (item) => {
    if (block.task === "reduction" && item.result) {
      return {
        explained_variance: item.result.explained_variance,
        reconstruction_rmse: item.result.reconstruction_rmse,
        ari: item.result.clustering_comparison?.ari,
        nmi: item.result.clustering_comparison?.nmi,
      };
    }
    return { ...(item.metrics || {}), ...(item.evaluation || {}) };
  };

  const candidateCols = metricOrderByTask[block.task] || [];
  const activeCols = candidateCols.filter((k) =>
    items.some((item) => typeof extractMetrics(item)[k] === "number")
  );

  const rows = items.map((item) => {
    const algName = ALG_LABELS[item.algorithm] || item.algorithm;
    const m = extractMetrics(item);
    const resObj = item.resource_usage || {};
    const evalFit = block.evaluation?.[item.algorithm]?.fit_seconds;
    const costParts = [];
    if (item.elapsed_seconds !== undefined) costParts.push(`耗时 ${fmt(item.elapsed_seconds, 3)} 秒`);
    if (resObj.fit_seconds !== undefined) costParts.push(`拟合 ${fmt(resObj.fit_seconds, 3)} 秒`);
    else if (evalFit !== undefined) costParts.push(`训练拟合 ${fmt(evalFit, 2)} 秒`);
    if (item.metrics?.elapsed_seconds !== undefined) costParts.push(`计算 ${fmt(item.metrics.elapsed_seconds, 3)} 秒`);
    if (item.metrics?.matrix_bytes) costParts.push(`矩阵 ${fmtBytes(item.metrics.matrix_bytes)}`);
    if (item.metrics?.embedding_bytes) costParts.push(`嵌入 ${fmtBytes(item.metrics.embedding_bytes)}`);
    if (resObj.model_bytes) costParts.push(`模型 ${fmtBytes(resObj.model_bytes)}`);

    const metricCells = activeCols.map((k) => {
      const val = m[k];
      if (typeof val !== "number") return `<td class="num">-</td>`;
      const formatted = k === "noise_ratio" ? `${fmt(val * 100, 1)}%` : fmt(val, 4);
      return `<td class="num"><strong>${formatted}</strong></td>`;
    }).join("");

    return `<tr>
      <td><strong>${esc(algName)}</strong></td>
      ${metricCells}
      <td class="num">${esc(costParts.join(" · ") || "-")}</td>
    </tr>`;
  }).join("");

  let diffSummary = "";
  if (block.comparison) {
    const c = block.comparison;
    if (c.top_k_overlap !== undefined) diffSummary = `两种算法前序榜单重合 ${c.top_k_overlap} 部电影。`;
    else if (c.probability_diff !== undefined) diffSummary = `两类分类模型的高分概率差 ${(c.probability_diff * 100).toFixed(2)}%，预测结论${c.same_prediction ? "一致" : "不同"}。`;
    else if (c.modularity_diff !== undefined) diffSummary = `模块度差值 ${fmt(Math.abs(c.modularity_diff), 5)}，${ALG_LABELS[c.higher_modularity] || c.higher_modularity} 图内聚性更高。`;
  }

  return `
    <div class="${items.length > 1 ? "split-2" : ""}">${mechanismCards}</div>
    <div class="panel">
      <div class="panel-head">
        <h3>实测指标与计算开销对照</h3>
        ${diffSummary ? `<span class="panel-meta">${esc(diffSummary)}</span>` : ""}
      </div>
      <div class="table-scroll">
        <table class="data-table">
          <thead>
            <tr>
              <th>算法</th>
              ${activeCols.map((k) => `<th class="num">${metricTip(k, METRIC_LABELS[k] || k)}</th>`).join("")}
              <th class="num">计算与存储开销</th>
            </tr>
          </thead>
          <tbody>${rows}</tbody>
        </table>
      </div>
    </div>
  `;
}

/* ---------- Provenance & Evidence View ---------- */
export function renderProvenanceHtml(record, block, sys) {
  const v = block.versions || record.versions || {};
  const split = v.split || sys?.cleaning?.split || {};
  const g = sys?.graph || {};
  const lims = (block.limitations || []).map((x) => `<li>${esc(x)}</li>`).join("");

  return `
    <div class="panel">
      <div class="panel-head"><h3>数据血缘、时间边界与版本绑定</h3></div>
      <dl class="kv-grid">
        <dt>清洗数据版本</dt><dd><span class="code-inline">${esc(v.data_version || "-")}</span></dd>
        <dt>规则与指标契约</dt><dd><span class="code-inline">${esc(v.rule_version || "-")} / ${esc(v.metric_version || "-")}</span></dd>
        <dt>用户模型版本</dt><dd><span class="code-inline">${esc(v.model_version || "-")}</span></dd>
        <dt>知识图谱版本</dt><dd><span class="code-inline">${esc(v.graph_version || "-")}</span></dd>
        <dt>训练截止 (T1)</dt><dd>${esc((split.t1 || "").slice(0, 10) || "-")} UTC（${fmt(split.train)} 条评分）</dd>
        <dt>验证 / 测试期</dt><dd>验证截止 ${esc((split.t2 || "").slice(0, 10) || "-")} UTC（验证 ${fmt(split.valid)} 条，测试 ${fmt(split.test)} 条）</dd>
        <dt>运行耗时</dt><dd class="num">${record.elapsed_seconds !== undefined ? `${fmt(record.elapsed_seconds, 2)} 秒` : "-"}</dd>
      </dl>
    </div>

    ${g.status === "READY" ? `
    <div class="panel">
      <div class="panel-head"><h3>知识图谱来源与投影规则</h3><span class="sem-status" data-tone="ok">校验通过</span></div>
      <dl class="kv-grid">
        <dt>实体来源</dt><dd>用户 (${esc(g.sources?.User)}) · 电影 (${esc(g.sources?.Movie)}) · 类型 (${esc(g.sources?.Genre)})</dd>
        <dt>关系来源</dt><dd>评分边 (${esc(g.sources?.RATED)}) · 类型边 (${esc(g.sources?.IN_GENRE)}) · 电影投影 (${esc(g.sources?.MOVIE_SIMILARITY)})</dd>
        <dt>投影权重公式</dt><dd>共同高分余弦 ${fmt(g.projection?.co_rating_weight, 2)} + 类型余弦 ${fmt(g.projection?.genre_weight, 2)}，单节点保留前 ${fmt(g.projection?.top_neighbors)} 个邻居</dd>
      </dl>
    </div>` : ""}

    ${lims ? `
    <div class="panel">
      <div class="panel-head"><h3>实验边界与已知局限</h3></div>
      <ul class="limitation-list">${lims}</ul>
    </div>` : ""}
  `;
}

/* ---------- Cross-Layer Entity Inspector Renderer ---------- */
export function renderEntityHtml(kind, data, genreLabel) {
  if (kind === "user") {
    const radar = (data.top_genres || []).length >= 3
      ? renderRadarChart({
          axes: data.top_genres.map((g) => ({ label: g.label })),
          series: [{ name: "偏好权重", color: SCI_PALETTE[0], fillOpacity: 0.22, values: data.top_genres.map((g) => g.score) }],
          maxVal: Math.max(...data.top_genres.map((g) => g.score), 0.5),
          size: 230,
        })
      : "";
    const grpRows = Object.entries(data.groups || {}).map(([alg, g]) => `
      <tr>
        <td>${esc(ALG_LABELS[alg] || alg)}</td>
        <td><span class="sem-status" data-tone="${g.is_noise ? "warn" : "ok"}">${g.is_noise ? "离群噪声" : "群体 " + g.cluster_id}</span></td>
        <td>${esc(g.summary)}</td>
      </tr>
    `).join("");
    const recRows = (data.recent_ratings || []).slice(0, 8).map((r) => `
      <tr>
        <td>${entityBtn("movie", r.movie.movie_id, r.movie.title)}</td>
        <td class="num"><strong>${r.rating} ★</strong></td>
      </tr>
    `).join("");

    return `
      <div class="drawer-section">
        <h3>用户 #${data.user_id} 基本画像</h3>
        <dl class="kv-grid">
          <dt>性别 / 年龄</dt><dd>${esc(data.attributes.gender)} · ${esc(data.attributes.age)}</dd>
          <dt>职业 / 邮编</dt><dd>${esc(data.attributes.occupation)} · ${esc(data.attributes.zip)}</dd>
          <dt>训练期评分</dt><dd class="num">${fmt(data.training_stats.rating_count)} 条 · 均分 ${fmt(data.training_stats.mean_rating, 2)}</dd>
        </dl>
      </div>
      ${radar ? `<div class="drawer-section"><h3>观影类型偏好轮廓</h3>${radar}</div>` : ""}
      ${grpRows ? `
      <div class="drawer-section">
        <h3>无监督分群归属</h3>
        <table class="data-table">
          <thead><tr><th>算法</th><th>群体</th><th>摘要</th></tr></thead>
          <tbody>${grpRows}</tbody>
        </table>
      </div>` : ""}
      <div class="drawer-section">
        <h3>训练期最近评分</h3>
        <table class="data-table">
          <thead><tr><th>电影</th><th class="num">评分</th></tr></thead>
          <tbody>${recRows}</tbody>
        </table>
      </div>
      <div class="drawer-section">
        <h3>以该用户发起分析</h3>
        <div class="quick-actions">
          <button type="button" class="primary-btn" data-drawer-run='${esc(JSON.stringify({ task: "recommend", user_id: data.user_id, count: 10 }))}'>推荐电影</button>
          <button type="button" class="ghost-btn" data-drawer-run='${esc(JSON.stringify({ task: "clustering", user_ids: [data.user_id] }))}'>偏好分群</button>
          <button type="button" class="ghost-btn" data-drawer-run='${esc(JSON.stringify({ task: "link", user_id: data.user_id, count: 10 }))}'>链接分析</button>
        </div>
      </div>
    `;
  }

  if (kind === "movie") {
    const relRows = (data.related || []).slice(0, 8).map((m) => `
      <tr>
        <td>${entityBtn("movie", m.movie_id, m.title)}</td>
        <td class="num">${fmt(m.weight, 4)}</td>
      </tr>
    `).join("");
    return `
      <div class="drawer-section">
        <h3>${esc(data.title)} (#${data.movie_id})</h3>
        <dl class="kv-grid">
          <dt>电影类型</dt><dd>${(data.genres || []).map(genreLabel).join("、")}</dd>
          <dt>训练期评分</dt><dd class="num">${fmt(data.training_stats.rating_count)} 条 · 均分 ${fmt(data.training_stats.mean_rating, 2)}</dd>
          <dt>默认图谱社区</dt><dd class="num">社区 ${data.default_community_id}（共 ${data.default_community_groups} 社区）</dd>
        </dl>
      </div>
      <div class="drawer-section">
        <h3>局部相似投影网络</h3>
        ${graphPanelShell({ id: "drawer-movie-kg", title: "一跳相似电影子图", compact: true, defaultLayout: "radial" })}
      </div>
      <div class="drawer-section">
        <h3>高权相似电影</h3>
        <table class="data-table">
          <thead><tr><th>电影</th><th class="num">投影边权</th></tr></thead>
          <tbody>${relRows}</tbody>
        </table>
      </div>
      <div class="drawer-section">
        <h3>以该电影发起分析</h3>
        <div class="quick-actions">
          <button type="button" class="primary-btn" data-drawer-run='${esc(JSON.stringify({ task: "community", movie_id: data.movie_id }))}'>所属社区子图</button>
          <button type="button" class="ghost-btn" data-drawer-run='${esc(JSON.stringify({ task: "link", movie_id: data.movie_id, count: 10 }))}'>链接分析</button>
          <button type="button" class="ghost-btn" data-drawer-run='${esc(JSON.stringify({ task: "classification", user_id: 344, movie_id: data.movie_id }))}'>高分预测</button>
        </div>
      </div>
    `;
  }

  // Genre entity
  const movieRows = (data.movies || []).map((m) => `
    <tr>
      <td>${entityBtn("movie", m.movie_id, m.title)}</td>
      <td class="num">#${m.movie_id}</td>
    </tr>
  `).join("");
  return `
    <div class="drawer-section">
      <h3>${esc(data.genre_zh)}类型</h3>
      <dl class="kv-grid">
        <dt>图谱电影数</dt><dd class="num">${fmt(data.movie_count)} 部</dd>
      </dl>
    </div>
    <div class="drawer-section">
      <h3>代表电影</h3>
      <table class="data-table">
        <thead><tr><th>电影</th><th class="num">编号</th></tr></thead>
        <tbody>${movieRows}</tbody>
      </table>
    </div>
    <div class="drawer-section">
      <h3>快捷分析</h3>
      <div class="quick-actions">
        <button type="button" class="primary-btn" data-drawer-run='${esc(JSON.stringify({ task: "link", genre: data.genre, count: 10 }))}'>按该类型运行链接分析</button>
      </div>
    </div>
  `;
}

export function mountDrawerMovieGraph(data, { genreLabel, onEntityClick }) {
  const panel = document.getElementById("drawer-movie-kg");
  if (!panel) return null;
  const nodes = [
    {
      id: `m:${data.movie_id}`,
      label: data.title,
      type: "seed",
      radius: 13,
      entityKind: "movie",
      entityId: String(data.movie_id),
      meta: `核心电影 #${data.movie_id}`,
    },
    ...(data.related || []).slice(0, 8).map((m) => ({
      id: `m:${m.movie_id}`,
      label: m.title,
      type: "movie",
      radius: 9,
      entityKind: "movie",
      entityId: String(m.movie_id),
      meta: `电影 #${m.movie_id} · ${(m.genres || []).map(genreLabel).join("、")}`,
    })),
  ];
  const edges = (data.related || []).slice(0, 8).map((m) => ({
    source: `m:${data.movie_id}`,
    target: `m:${m.movie_id}`,
    type: "SIMILARITY",
    weight: m.weight,
    label: `相似度 ${fmt(m.weight, 3)}`,
  }));
  return mountKnowledgeGraph(panel, { nodes, edges, defaultLayout: "radial" }, {
    onNodeClick: (node) => {
      if (node.entityKind && node.entityId && node.entityId !== String(data.movie_id)) {
        onEntityClick(node.entityKind, node.entityId, panel);
      }
    },
  });
}
