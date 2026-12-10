import { apiJson, esc, fmt } from "./modules/constants.js";
import { renderMarkdown } from "./modules/markdown.js";

const $ = (id) => document.getElementById(id);

const state = {
  presets: [],
  comparisons: [],
  activeId: null,
  activeRecord: null,
  activeTab: "trace", // trace | metrics | answers
  selectedPresetId: null,
  composerOpen: true,
  busy: false,
};

function fmtSignedPct(val) {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return "-";
  const num = Number(val);
  if (num > 0) return `节省 ${num.toFixed(1)}%`;
  if (num < 0) return `增加 ${Math.abs(num).toFixed(1)}%`;
  return "持平 0.0%";
}

function fmtShortDelta(val) {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return "-";
  const num = Number(val);
  if (num > 0) return `-${num.toFixed(1)}%`;
  if (num < 0) return `+${Math.abs(num).toFixed(1)}%`;
  return "0%";
}

function setFeedback(text, tone = "info") {
  const box = $("compare-feedback");
  if (!text) {
    box.hidden = true;
    box.textContent = "";
    return;
  }
  box.hidden = false;
  box.dataset.tone = tone;
  box.textContent = text;
}

function setComposerOpen(open) {
  state.composerOpen = Boolean(open);
  const shell = $("composer-shell");
  shell.dataset.open = String(state.composerOpen);
  const toggleBtn = $("toggle-composer-btn");
  if (toggleBtn) {
    toggleBtn.setAttribute("aria-expanded", String(state.composerOpen));
    toggleBtn.textContent = state.composerOpen ? "收起编辑" : "编辑并重跑";
  }
}

function setBusy(busy) {
  state.busy = busy;
  $("run-both-btn").disabled = busy;
  $("run-standard-only").disabled = busy;
  $("run-ptc-only").disabled = busy;
  $("compare-prompt").disabled = busy;
  $("compare-scope").disabled = busy;
}

function renderPresets() {
  const row = $("preset-row");
  row.innerHTML = state.presets
    .map(
      (p) => `
      <button type="button" class="preset-chip ${state.selectedPresetId === p.id ? "is-selected" : ""}" data-preset-id="${esc(p.id)}">
        ${esc(p.label)}
      </button>`
    )
    .join("");
}

function renderHistoryList() {
  $("compare-count").textContent = String(state.comparisons.length);
  const list = $("compare-list");
  if (!state.comparisons.length) {
    list.innerHTML = `<li class="compare-item" style="cursor:default"><span class="compare-item-meta">暂无对照记录</span></li>`;
    return;
  }
  list.innerHTML = state.comparisons
    .map((item) => {
      const hasBoth = item.standard_total_tokens != null && item.ptc_total_tokens != null;
      const saving = Number(item.saving_pct || 0);
      const tone = hasBoth ? (saving >= 0 ? "ok" : "warn") : "neutral";
      const badgeText = hasBoth
        ? saving >= 0
          ? `省 ${saving.toFixed(1)}%`
          : `增 ${Math.abs(saving).toFixed(1)}%`
        : (item.modes_executed || []).join(" / ");
      return `
        <li>
          <button type="button" class="compare-item ${item.comparison_id === state.activeId ? "is-active" : ""}" data-comparison-id="${esc(item.comparison_id)}">
            <span class="compare-item-title">${esc(item.label || item.comparison_id)}</span>
            <span class="compare-item-meta num">
              <span>${hasBoth ? `${fmt(item.standard_total_tokens)} → ${fmt(item.ptc_total_tokens)}` : esc(item.model || "")}</span>
              <span class="delta-pill" data-tone="${tone}">${esc(badgeText)}</span>
            </span>
          </button>
        </li>`;
    })
    .join("");
}

function syncCompactHeader(record) {
  const bar = $("composer-bar-compact");
  if (!record) {
    bar.hidden = true;
    setComposerOpen(true);
    return;
  }
  bar.hidden = false;
  $("compact-record-title").textContent = record.label || "模式对照";

  const pill = $("compact-consistency");
  if (record.consistency) {
    pill.hidden = false;
    pill.dataset.tone = record.consistency.consistent ? "ok" : "bad";
    pill.textContent = record.consistency.consistent
      ? `指标完全一致（${record.consistency.checked_items} 项）`
      : "结果存在差异";
  } else {
    pill.hidden = true;
  }

  const temp = record.parameters?.temperature ?? 0;
  const thinkLabel = record.parameters?.thinking === "disabled" ? "关闭思考" : "开启思考";
  $("compact-meta").textContent = `${record.model || "-"} · 随机度 ${temp} · ${thinkLabel}`;
}

function renderMetricBarRow(name, stdVal, ptcVal, unit = "") {
  const maxVal = Math.max(Number(stdVal) || 0, Number(ptcVal) || 0, 1);
  const stdW = Math.max(2, Math.round(((Number(stdVal) || 0) / maxVal) * 100));
  const ptcW = Math.max(2, Math.round(((Number(ptcVal) || 0) / maxVal) * 100));
  const saved = (Number(stdVal) || 0) - (Number(ptcVal) || 0);
  const pct = stdVal > 0 ? (saved / stdVal) * 100 : 0;
  const tone = saved >= 0 ? "ok" : "warn";

  return `
    <div class="metric-bar-group">
      <span class="metric-bar-name">${esc(name)}</span>
      <div class="metric-bar-tracks">
        <div class="metric-bar-line">
          <div class="bar-track"><div class="bar-fill is-standard" style="width:${stdW}%"></div></div>
          <span class="bar-num num">${fmt(stdVal)}${unit}</span>
        </div>
        <div class="metric-bar-line">
          <div class="bar-track"><div class="bar-fill is-ptc" style="width:${ptcW}%"></div></div>
          <span class="bar-num is-ptc num">${fmt(ptcVal)}${unit}</span>
        </div>
      </div>
      <div class="metric-bar-delta">
        <span class="delta-pill num" data-tone="${tone}">${fmtShortDelta(pct)}</span>
      </div>
    </div>
  `;
}

function renderHeroSurface(record) {
  const m = record.metrics || {};
  const hasBoth = Boolean(record.runs?.standard && record.runs?.ptc && m.total_tokens);
  const promptText = record.prompt || "";

  if (!hasBoth) {
    const mode = record.runs?.ptc ? "ptc" : "standard";
    const run = record.runs?.[mode];
    const u = run?.token_usage || {};
    return `
      <section class="hero-surface">
        <div class="hero-facts">
          <div class="hero-fact"><span class="hero-fact-label">当前模式</span><span class="hero-fact-val">${mode === "ptc" ? "PTC 模式" : "标准模式"}</span></div>
          <div class="hero-fact"><span class="hero-fact-label">总 Token</span><span class="hero-fact-val num">${fmt(u.total_tokens || 0)}</span></div>
          <div class="hero-fact"><span class="hero-fact-label">请求 / 调用</span><span class="hero-fact-val num">${run?.llm_request_count || 0} 轮 / ${run?.actual_tool_call_count || 0} 次</span></div>
        </div>
        <details class="prompt-disclosure">
          <summary>
            <span class="prompt-tag">提示词</span>
            <span class="prompt-preview">${esc(promptText)}</span>
            <span class="prompt-expand-hint"></span>
          </summary>
        </details>
      </section>
    `;
  }

  const tot = m.total_tokens;
  const inp = m.prompt_tokens;
  const out = m.completion_tokens;
  const ret = m.returned_chars_to_model;
  const req = m.llm_requests;
  const calls = m.actual_tool_calls;
  const elapsed = m.elapsed_seconds || {};
  const heroTone = tot.saved >= 0 ? "ok" : "warn";
  const absDelta = Math.abs(tot.saved);
  const deltaWord = tot.saved >= 0 ? `节省 ${fmt(absDelta)} Token` : `多耗 ${fmt(absDelta)} Token`;

  return `
    <section class="hero-surface">
      <div class="hero-grid">
        <div class="hero-headline">
          <span class="hero-kicker">总 Token 对比（标准模式 → PTC 模式）</span>
          <div class="hero-figure-row">
            <strong class="hero-big-delta num" data-tone="${heroTone}">${fmtSignedPct(tot.saving_pct)}</strong>
          </div>
          <div class="hero-total-line num">
            <strong>${fmt(tot.standard)}</strong> → <strong>${fmt(tot.ptc)}</strong>（${deltaWord}）
          </div>
          <div class="hero-facts">
            <div class="hero-fact">
              <span class="hero-fact-label">模型请求</span>
              <span class="hero-fact-val num">${req.standard} → ${req.ptc} 轮</span>
            </div>
            <div class="hero-fact">
              <span class="hero-fact-label">业务工具调用</span>
              <span class="hero-fact-val num">${calls.standard} / ${calls.ptc} 次</span>
            </div>
            <div class="hero-fact">
              <span class="hero-fact-label">运行耗时</span>
              <span class="hero-fact-val num">${Number(elapsed.standard || 0).toFixed(1)}s → ${Number(elapsed.ptc || 0).toFixed(1)}s</span>
            </div>
          </div>
        </div>

        <div class="chart-stack">
          <div class="chart-legend-row">
            <span>四维消耗对比</span>
            <span class="legend-items">
              <span class="legend-item"><span class="legend-swatch is-standard"></span>标准模式</span>
              <span class="legend-item"><span class="legend-swatch is-ptc"></span>PTC 模式</span>
            </span>
          </div>
          ${renderMetricBarRow("总 Token", tot.standard, tot.ptc)}
          ${renderMetricBarRow("输入 Token", inp.standard, inp.ptc)}
          ${renderMetricBarRow("输出 Token", out.standard, out.ptc)}
          ${renderMetricBarRow("回传上下文", ret.standard, ret.ptc, " 字")}
        </div>
      </div>

      <details class="prompt-disclosure">
        <summary>
          <span class="prompt-tag">统一提示词</span>
          <span class="prompt-preview">${esc(promptText)}</span>
          <span class="prompt-expand-hint"></span>
        </summary>
      </details>
    </section>
  `;
}

function renderTracePanel(record) {
  const std = record.runs?.standard;
  const ptc = record.runs?.ptc;

  const stdCol = std
    ? (() => {
        const u = std.token_usage || {};
        const ctx = std.context_profile || {};
        const events = std.tool_events || [];
        return `
          <article class="mode-panel">
            <div class="mode-panel-head">
              <span class="mode-badge"><span class="mode-dot is-standard"></span>标准模式</span>
              <span class="code-work-meta num">${std.llm_request_count} 轮请求 · ${std.actual_tool_call_count} 次调用</span>
            </div>
            <div class="mode-stats-inline num">
              <span>输入 <strong>${fmt(u.prompt_tokens || 0)}</strong></span>
              <span>输出 <strong>${fmt(u.completion_tokens || 0)}</strong></span>
              <span>总计 <strong>${fmt(u.total_tokens || 0)}</strong></span>
              <span>回传 <strong>${fmt(ctx.returned_to_model_chars || 0)}</strong> 字符</span>
            </div>
            <details class="code-work-block" open>
              <summary class="code-work-head">
                <span>原生工具调用明细</span>
                <span class="code-work-meta num">共 ${events.length} 次 · ${std.elapsed_seconds}s</span>
              </summary>
              <div class="code-work-body">
                <div class="table-scroll">
                  <table class="data-table">
                    <thead><tr><th>轮次</th><th>工具</th><th>参数</th><th>耗时</th><th>回传体积</th><th>状态</th></tr></thead>
                    <tbody>
                      ${events
                        .map(
                          (ev) => `
                        <tr>
                          <td class="num">R${ev.turn}</td>
                          <td class="mono">${esc(ev.tool_name)}</td>
                          <td class="mono">${esc(JSON.stringify(ev.arguments || {}))}</td>
                          <td class="num">${ev.elapsed_seconds}s</td>
                          <td class="num">${fmt(ev.returned_to_model_chars)} 字</td>
                          <td><span class="${ev.ok ? "status-plain" : "status-alert"}">${ev.ok ? "成功" : "异常"}</span></td>
                        </tr>`
                        )
                        .join("")}
                    </tbody>
                  </table>
                </div>
              </div>
            </details>
          </article>
        `;
      })()
    : `<article class="mode-panel"><div class="mode-panel-head"><span class="mode-badge"><span class="mode-dot is-standard"></span>标准模式</span><span class="code-work-meta">未运行</span></div></article>`;

  const ptcCol = ptc
    ? (() => {
        const u = ptc.token_usage || {};
        const ctx = ptc.context_profile || {};
        const blocks = ptc.ptc_blocks || [];
        return `
          <article class="mode-panel">
            <div class="mode-panel-head">
              <span class="mode-badge"><span class="mode-dot is-ptc"></span>PTC 模式</span>
              <span class="code-work-meta num">${ptc.llm_request_count} 轮请求 · ${ptc.actual_tool_call_count} 次子调用</span>
            </div>
            <div class="mode-stats-inline num">
              <span>输入 <strong>${fmt(u.prompt_tokens || 0)}</strong></span>
              <span>输出 <strong>${fmt(u.completion_tokens || 0)}</strong></span>
              <span>总计 <strong>${fmt(u.total_tokens || 0)}</strong></span>
              <span>回传 <strong>${fmt(ctx.returned_to_model_chars || 0)}</strong> 字符</span>
            </div>
            ${blocks
              .map(
                (blk, idx) => `
              <details class="code-work-block" ${idx === 0 ? "open" : ""}>
                <summary class="code-work-head">
                  <span>代码工作视图 · ${esc(blk.description || `程序 #${idx + 1}`)}</span>
                  <span class="code-work-meta num">子调用 ×${blk.sub_call_count} · ${blk.elapsed_seconds}s</span>
                </summary>
                <div class="code-work-body">
                  <div>
                    <div class="sub-section-title">TypeScript 编排程序</div>
                    <pre class="code-stage"><code>${esc(blk.code || "")}</code></pre>
                  </div>
                  ${
                    (blk.sub_calls || []).length
                      ? `<div>
                          <div class="sub-section-title">沙箱内原子工具调用（${blk.sub_calls.length} 次）</div>
                          <div class="table-scroll">
                            <table class="data-table">
                              <thead><tr><th>#</th><th>工具</th><th>参数</th><th>耗时</th><th>原始输出</th><th>状态</th></tr></thead>
                              <tbody>
                                ${blk.sub_calls
                                  .map(
                                    (sc) => `
                                  <tr>
                                    <td class="num">${sc.call_id}</td>
                                    <td class="mono">${esc(sc.tool_name)}</td>
                                    <td class="mono">${esc(JSON.stringify(sc.arguments || {}))}</td>
                                    <td class="num">${sc.elapsed_seconds}s</td>
                                    <td class="num">${fmt(sc.raw_result_chars)} 字</td>
                                    <td><span class="${sc.ok ? "status-plain" : "status-alert"}">${sc.ok ? "成功" : "异常"}</span></td>
                                  </tr>`
                                  )
                                  .join("")}
                              </tbody>
                            </table>
                          </div>
                        </div>`
                      : ""
                  }
                  <details>
                    <summary class="sub-section-title" style="cursor:pointer">查看回传模型的精炼摘要（${fmt(blk.returned_to_model_chars)} 字符）</summary>
                    <pre class="code-stage is-compact" style="margin-top:6px"><code>${esc(blk.output_for_model || "")}</code></pre>
                  </details>
                </div>
              </details>`
              )
              .join("")}
          </article>
        `;
      })()
    : `<article class="mode-panel"><div class="mode-panel-head"><span class="mode-badge"><span class="mode-dot is-ptc"></span>PTC 模式</span><span class="code-work-meta">未运行</span></div></article>`;

  return `<section class="dual-columns view-panel">${stdCol}${ptcCol}</section>`;
}

function renderMetricsPanel(record) {
  const run = record.runs?.ptc || record.runs?.standard;
  const rows = run?.canonical_results || [];
  if (!rows.length) {
    return `<section class="table-surface view-panel"><p class="meta-inline">本次对照无结构化明细记录。</p></section>`;
  }
  const firstTool = rows[0].tool;

  if (firstTool === "evaluate_genre_pca") {
    return `
      <section class="table-surface view-panel">
        <div class="table-scroll">
          <table class="data-table">
            <thead>
              <tr>
                <th>电影类型</th><th>拟合 / 验证 / 测试</th><th>推荐维数</th><th>压缩比例</th>
                <th>测试保留率</th><th>重构 RMSE</th><th>验收状态</th><th>回退 / 抽查</th><th>最差用户（保留数）</th>
              </tr>
            </thead>
            <tbody>
              ${rows
                .map((r) => {
                  if (r.status !== "SUCCESS") {
                    return `<tr><td>${esc(r.genre)}</td><td colspan="8">${esc(r.reason || "异常")}</td></tr>`;
                  }
                  const sc = r.split_counts || {};
                  const wu = r.worst_user || {};
                  return `
                    <tr>
                      <td><strong>${esc(r.genre)}</strong></td>
                      <td class="num">${sc.fit} / ${sc.valid} / ${sc.test}</td>
                      <td class="num">${r.recommended_dim}</td>
                      <td class="num">${(r.compression_ratio * 100).toFixed(2)}%</td>
                      <td class="num">${(r.test_retention * 100).toFixed(2)}%</td>
                      <td class="num">${Number(r.test_rmse).toFixed(6)}</td>
                      <td><span class="${r.acceptance_status === "通过" ? "status-plain" : "status-alert"}">${esc(r.acceptance_status)}</span></td>
                      <td class="num">${r.fallback_candidate_count} / ${r.sampled_count}</td>
                      <td class="num">${wu.user_id}（${wu.retained_count}/10）</td>
                    </tr>`;
                })
                .join("")}
            </tbody>
          </table>
        </div>
      </section>
    `;
  }

  if (firstTool === "evaluate_genre_kmeans") {
    return `
      <section class="table-surface view-panel">
        <div class="table-scroll">
          <table class="data-table">
            <thead>
              <tr>
                <th>电影类型</th><th>拟合 / 验证 / 测试</th><th>选定 K</th><th>验证轮廓系数</th>
                <th>测试轮廓系数</th><th>平均平方簇心距离</th><th>需核查 / 抽查</th><th>最差用户（轮廓系数）</th>
              </tr>
            </thead>
            <tbody>
              ${rows
                .map((r) => {
                  if (r.status !== "SUCCESS") {
                    return `<tr><td>${esc(r.genre)}</td><td colspan="7">${esc(r.reason || "异常")}</td></tr>`;
                  }
                  const sc = r.split_counts || {};
                  const wu = r.worst_user || {};
                  return `
                    <tr>
                      <td><strong>${esc(r.genre)}</strong></td>
                      <td class="num">${sc.fit} / ${sc.valid} / ${sc.test}</td>
                      <td class="num">${r.selected_k}</td>
                      <td class="num">${Number(r.valid_silhouette).toFixed(6)}</td>
                      <td class="num">${Number(r.test_silhouette).toFixed(6)}</td>
                      <td class="num">${Number(r.mean_squared_centroid_distance).toFixed(6)}</td>
                      <td class="num">${r.needs_review_count} / ${r.sampled_count}</td>
                      <td class="num">${wu.user_id}（${Number(wu.silhouette).toFixed(4)}）</td>
                    </tr>`;
                })
                .join("")}
            </tbody>
          </table>
        </div>
      </section>
    `;
  }

  return `<section class="table-surface view-panel"><pre class="code-stage"><code>${esc(JSON.stringify(rows, null, 2))}</code></pre></section>`;
}

function renderAnswersPanel(record) {
  const std = record.runs?.standard;
  const ptc = record.runs?.ptc;
  return `
    <section class="dual-columns view-panel">
      <article class="mode-panel">
        <div class="mode-panel-head">
          <span class="mode-badge"><span class="mode-dot is-standard"></span>标准模式输出</span>
          <span class="code-work-meta num">${std ? `${fmt(std.token_usage?.completion_tokens || 0)} 输出 Token` : "未运行"}</span>
        </div>
        <div class="answer-surface md-body">${std ? renderMarkdown(std.answer || "（无文本输出）") : "未运行"}</div>
      </article>
      <article class="mode-panel">
        <div class="mode-panel-head">
          <span class="mode-badge"><span class="mode-dot is-ptc"></span>PTC 模式输出</span>
          <span class="code-work-meta num">${ptc ? `${fmt(ptc.token_usage?.completion_tokens || 0)} 输出 Token` : "未运行"}</span>
        </div>
        <div class="answer-surface md-body">${ptc ? renderMarkdown(ptc.answer || "（无文本输出）") : "未运行"}</div>
      </article>
    </section>
  `;
}

function positionTabIndicator() {
  const tabs = $("compare-view-tabs");
  const indicator = $("compare-tab-indicator");
  if (!tabs || !indicator) return;
  const activeBtn = tabs.querySelector('button[aria-selected="true"]');
  if (!activeBtn) return;
  const x = activeBtn.offsetLeft - 3;
  indicator.style.width = `${activeBtn.offsetWidth}px`;
  indicator.style.transform = `translateX(${x}px)`;
}

function renderActiveViewBody(record) {
  const slot = $("compare-view-slot");
  if (!slot || !record) return;
  if (state.activeTab === "metrics") {
    slot.innerHTML = renderMetricsPanel(record);
  } else if (state.activeTab === "answers") {
    slot.innerHTML = renderAnswersPanel(record);
  } else {
    slot.innerHTML = renderTracePanel(record);
  }
}

function renderComparison(record, { animate = true } = {}) {
  state.activeRecord = record;
  syncCompactHeader(record);

  const root = $("compare-result-root");
  if (!record) {
    root.classList.remove("is-switching");
    root.innerHTML = `
      <div class="compare-empty">
        <h1>标准模式与 PTC 模式对照</h1>
        <p>选择上方分析场景或输入提示词，在相同模型、参数与业务工具下对比两种调用模式的 Token 消耗、执行轨迹与结果一致性。</p>
      </div>`;
    return;
  }

  root.innerHTML = `
    ${renderHeroSurface(record)}
    <div class="view-bar">
      <div class="compare-tabs" id="compare-view-tabs" role="tablist" aria-label="对照视角">
        <span class="compare-tab-indicator" id="compare-tab-indicator" aria-hidden="true"></span>
        <button type="button" role="tab" aria-selected="${state.activeTab === "trace"}" data-tab="trace">执行轨迹与代码视图</button>
        <button type="button" role="tab" aria-selected="${state.activeTab === "metrics"}" data-tab="metrics">核心指标核对表</button>
        <button type="button" role="tab" aria-selected="${state.activeTab === "answers"}" data-tab="answers">模型输出对照</button>
      </div>
    </div>
    <div id="compare-view-slot"></div>
  `;

  renderActiveViewBody(record);
  requestAnimationFrame(positionTabIndicator);

  if (animate) {
    root.classList.remove("is-switching");
    void root.offsetWidth;
    root.classList.add("is-switching");
  }

  $("compare-view-tabs").addEventListener("click", (evt) => {
    const btn = evt.target.closest("button[data-tab]");
    if (!btn || btn.dataset.tab === state.activeTab) return;
    state.activeTab = btn.dataset.tab;
    $("compare-view-tabs").querySelectorAll("button[data-tab]").forEach((b) => {
      b.setAttribute("aria-selected", String(b.dataset.tab === state.activeTab));
    });
    positionTabIndicator();
    renderActiveViewBody(state.activeRecord);
  });
}

async function loadComparisonById(id, { animate = true } = {}) {
  try {
    const rec = await apiJson(`/api/harness/comparisons/${encodeURIComponent(id)}`);
    state.activeId = id;
    $("compare-prompt").value = rec.prompt || "";
    if (rec.scope) $("compare-scope").value = rec.scope;
    state.selectedPresetId = rec.scenario_id || null;
    setComposerOpen(false);
    renderPresets();
    renderHistoryList();
    renderComparison(rec, { animate });
  } catch (err) {
    setFeedback(err.message, "bad");
  }
}

async function refreshHistory(selectFirst = false) {
  const data = await apiJson("/api/harness/comparisons");
  state.comparisons = data.comparisons || [];
  renderHistoryList();
  if (selectFirst && state.comparisons.length && !state.activeId) {
    await loadComparisonById(state.comparisons[0].comparison_id, { animate: false });
  }
}

async function executeCompare(modes) {
  const prompt = $("compare-prompt").value.trim();
  if (!prompt) {
    setFeedback("请先选择分析场景或输入提示词。", "bad");
    return;
  }
  const scope = $("compare-scope").value;
  const matchedPreset = state.presets.find((p) => p.id === state.selectedPresetId && p.prompt === prompt);
  setBusy(true);
  setFeedback(
    modes.length === 2
      ? "正在依次运行标准模式与 PTC 模式并核对结果一致性..."
      : `正在运行 ${modes[0] === "ptc" ? "PTC 模式" : "标准模式"}...`,
    "info"
  );
  try {
    const rec = await apiJson("/api/harness/compare", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        prompt,
        scope,
        modes,
        label: matchedPreset ? matchedPreset.label : prompt.slice(0, 28),
        scenario_id: matchedPreset ? matchedPreset.id : null,
      }),
    });
    setFeedback("");
    state.activeId = rec.comparison_id;
    setComposerOpen(false);
    await refreshHistory(false);
    renderComparison(rec, { animate: true });
  } catch (err) {
    setFeedback(err.message, "bad");
  } finally {
    setBusy(false);
  }
}

async function init() {
  try {
    const meta = await apiJson("/api/harness/presets");
    state.presets = meta.presets || [];
    const llmCfg = meta.llm || {};
    $("compare-model-name").textContent = llmCfg.configured
      ? `${llmCfg.model || "已配置"}`
      : "未配置模型密钥";
    $("compare-model-pill").dataset.tone = llmCfg.configured ? "ok" : "warn";
    renderPresets();

    const urlId = new URLSearchParams(window.location.search).get("id");
    await refreshHistory(!urlId);
    if (urlId) {
      await loadComparisonById(urlId, { animate: false });
    }
  } catch (err) {
    setFeedback(err.message, "bad");
  }

  $("toggle-composer-btn").addEventListener("click", () => {
    setComposerOpen(!state.composerOpen);
    if (state.composerOpen) $("compare-prompt").focus();
  });

  $("preset-row").addEventListener("click", (evt) => {
    const btn = evt.target.closest("button[data-preset-id]");
    if (!btn) return;
    const preset = state.presets.find((p) => p.id === btn.dataset.presetId);
    if (!preset) return;
    state.selectedPresetId = preset.id;
    $("compare-prompt").value = preset.prompt;
    $("compare-scope").value = preset.scope;
    renderPresets();
  });

  $("compare-list").addEventListener("click", (evt) => {
    const btn = evt.target.closest("button[data-comparison-id]");
    if (!btn || state.busy) return;
    if (btn.dataset.comparisonId === state.activeId) return;
    loadComparisonById(btn.dataset.comparisonId, { animate: true });
  });

  $("new-compare-btn").addEventListener("click", () => {
    state.activeId = null;
    state.selectedPresetId = null;
    $("compare-prompt").value = "";
    renderPresets();
    renderHistoryList();
    renderComparison(null, { animate: false });
    setComposerOpen(true);
    $("compare-prompt").focus();
  });

  $("compare-form").addEventListener("submit", (evt) => {
    evt.preventDefault();
    executeCompare(["standard", "ptc"]);
  });

  $("run-standard-only").addEventListener("click", () => executeCompare(["standard"]));
  $("run-ptc-only").addEventListener("click", () => executeCompare(["ptc"]));

  window.addEventListener("resize", () => requestAnimationFrame(positionTabIndicator));
}

init();
