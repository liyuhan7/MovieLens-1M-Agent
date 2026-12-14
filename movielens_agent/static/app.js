import {
  ALG_LABELS,
  apiJson,
  CAPABILITY_GROUPS,
  esc,
  fmt,
  fmtRelativeTime,
  STARTERS,
  STATE_LABELS,
  statusTone,
  TASK_ALGS,
} from "./modules/constants.js";
import { SessionStore } from "./modules/sessions.js";
import { renderMarkdown } from "./modules/markdown.js";
import {
  mountClusteringInteractive,
  mountCommunityInteractive,
  mountDrawerMovieGraph,
  mountLinkInteractive,
  mountOverviewInteractive,
  mountRecommendInteractive,
  mountReductionInteractive,
  renderClassificationHtml,
  renderCleaningHtml,
  renderClusteringHtml,
  renderCommunityHtml,
  renderCompareHtml,
  renderEntityHtml,
  renderLinkHtml,
  renderOverviewHtml,
  renderProvenanceHtml,
  renderRecommendHtml,
  renderReductionHtml,
} from "./modules/views.js";

const $ = (id) => document.getElementById(id);

const store = new SessionStore();

const appState = {
  system: null,
  runsCache: new Map(), // run_id -> full run record
  savedRuns: [],
  activeSubtaskIdx: 0,
  activeView: "result",
  toolMode: "standard",
  cleaningTable: "ratings",
  busy: false,
  requestSeq: 0,
  overlay: null,
  overlayOpener: null,
  drawerRequest: 0,
  configRequest: 0,
  sessionFilter: "",
  cleanups: [],
  drawerCleanup: null,
};

function runCleanups() {
  for (const fn of appState.cleanups) {
    try { fn(); } catch { /* noop */ }
  }
  appState.cleanups = [];
}

function registerCleanup(fn) {
  if (typeof fn === "function") appState.cleanups.push(fn);
}

function genreLabel(key) {
  const found = (appState.system?.genres || []).find((g) => g.key === key);
  return found ? found.label : key;
}

function layerReady(layer) {
  return appState.system?.[layer]?.status === "READY";
}

function setCanvasStatus(code) {
  const el = $("canvas-status");
  el.textContent = STATE_LABELS[code] || code || "未知";
  el.dataset.tone = statusTone(code);
}

function setCanvasInfo(text) {
  const wrap = $("canvas-info-wrap");
  const tip = $("canvas-info-text");
  if (!text) {
    wrap.hidden = true;
    tip.textContent = "";
  } else {
    wrap.hidden = false;
    tip.textContent = text;
  }
}

/* ---------- Topbar & System Status ---------- */
async function loadSystemStatus() {
  try {
    appState.system = await apiJson("/api/system/status");
    updateTopLineage();
    populateGenreSelects();
    renderCapabilityNav();
    renderStarters();
    syncToolForm();
    await loadRecentRuns();
    await syncActiveSessionView();
  } catch (err) {
    setCanvasStatus("DATA_UNAVAILABLE");
    $("canvas-body").innerHTML = `<div class="alert-strip" data-tone="bad">无法连接后端服务：${esc(err.message)}</div>`;
  }
}

function updateTopLineage() {
  const sys = appState.system;
  for (const key of ["cleaning", "analytics", "graph"]) {
    const ok = sys[key]?.status === "READY";
    const btn = $("step-" + key);
    btn.dataset.tone = ok ? "ok" : "bad";
    btn.title = ok ? `${btn.textContent.trim()}：就绪` : `${btn.textContent.trim()}：${sys[key]?.reason || "异常"}`;
  }
  const tipWrap = $("llm-status-tip");
  const tipText = $("llm-tooltip-text");
  const cfgBtn = $("open-llm-modal");
  tipWrap.hidden = false;
  if (sys.llm_configured) {
    cfgBtn.dataset.tone = "ok";
    const modelName = sys.llm?.model || "deepseek-flash";
    tipText.textContent = `当前模型为 ${modelName}。`;
  } else {
    cfgBtn.dataset.tone = "warn";
    tipText.textContent = "配置密钥后可直接提问。你也可以选择参数运行分析。";
  }
}

function populateGenreSelects() {
  const genres = appState.system?.genres || [];
  const opts = genres.map((g) => `<option value="${esc(g.key)}">${esc(g.label)}</option>`).join("");
  $("f-exclude").innerHTML = `<option value="">不排除</option>${opts}`;
  $("f-genre").innerHTML = opts;
}

async function loadRecentRuns() {
  try {
    const res = await apiJson("/api/agent/runs?limit=8");
    appState.savedRuns = res.runs || [];
    renderSavedRuns();
  } catch {
    appState.savedRuns = [];
  }
}

/* ---------- Column 1: Session Rail ---------- */
function renderSessionList() {
  const list = store.list(appState.sessionFilter);
  const activeId = store.active().id;
  $("session-count").textContent = String(store.sessions.length);

  $("session-list").innerHTML = list.map((s) => {
    const isActive = s.id === activeId;
    const runCount = s.messages.filter((m) => m.role === "agent" && m.runId).length;
    const metaText = `${runCount ? `${runCount} 次分析 · ` : ""}${fmtRelativeTime(s.updatedAt)}`;
    return `
      <li class="session-item ${isActive ? "is-active" : ""}" data-session-id="${esc(s.id)}">
        <button type="button" class="session-select" data-select-session="${esc(s.id)}">
          <span class="session-name">${esc(s.title)}</span>
          <span class="session-meta">${esc(metaText)}</span>
        </button>
        <div class="session-actions">
          <button type="button" class="session-act-btn" data-rename-session="${esc(s.id)}" title="重命名" aria-label="重命名会话">
            <svg width="12" height="12" viewBox="0 0 16 16" fill="none"><path d="M11.2 2.5L13.5 4.8L5.3 13H3V10.7L11.2 2.5Z" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round"/></svg>
          </button>
          <button type="button" class="session-act-btn is-danger" data-delete-session="${esc(s.id)}" title="删除" aria-label="删除会话">
            <svg width="12" height="12" viewBox="0 0 16 16" fill="none"><path d="M4 4L12 12M12 4L4 12" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/></svg>
          </button>
        </div>
      </li>
    `;
  }).join("");
}

function renderCapabilityNav() {
  $("capability-nav").innerHTML = CAPABILITY_GROUPS.map((grp) => `
    <div class="cap-group-label">${esc(grp.group)}</div>
    ${grp.items.map((item) => {
      const blocked = !layerReady(item.requires);
      return `<button type="button" class="cap-btn" data-quick-task="${esc(item.task)}" ${blocked ? "disabled" : ""}>
        <span>${esc(item.label)}</span>
      </button>`;
    }).join("")}
  `).join("");
}

function renderSavedRuns() {
  const sec = $("recent-runs-section");
  const ul = $("saved-run-list");
  const countEl = $("saved-run-count");
  if (!appState.savedRuns.length) {
    sec.hidden = true;
    if (countEl) countEl.textContent = "";
    return;
  }
  sec.hidden = false;
  const shown = appState.savedRuns.slice(0, 6);
  if (countEl) countEl.textContent = String(shown.length);
  ul.innerHTML = shown.map((r) => `
    <li>
      <button type="button" class="saved-run-btn" data-open-saved-run="${esc(r.run_id)}">
        <strong>${esc(r.question || r.title || "历史分析")}</strong>
        <span>${esc(r.title || "")} · ${esc(fmtRelativeTime(r.updated_at))}</span>
      </button>
    </li>
  `).join("");
}

/* ---------- Column 2: Chat Stream & Unified Composer ---------- */
function renderStarters() {
  const box = $("starter-list");
  if (!box) return;
  box.innerHTML = STARTERS.map((item, idx) => {
    const blocked = !layerReady(item.requires);
    return `<button type="button" class="starter-item" data-starter="${idx}" ${blocked ? "disabled" : ""}>
      <strong>${esc(item.label)}</strong>
      <span>${blocked ? "数据未就绪" : esc(item.prompt)}</span>
    </button>`;
  }).join("");
}

function renderChatStream() {
  const sess = store.active();
  $("active-session-title").textContent = sess.title;
  const feed = $("chat-feed");

  if (!sess.messages.length) {
    feed.innerHTML = `
      <div class="welcome" id="welcome-view">
        <h2>开始分析</h2>
        <div class="starter-list" id="starter-list"></div>
      </div>
    `;
    renderStarters();
  } else {
    feed.innerHTML = sess.messages.map((m) => {
      if (m.role === "user") {
        return `<div class="msg msg-user"><div class="bubble md-body">${renderMarkdown(m.text)}</div></div>`;
      }
      if (m.role === "error") {
        const needConfig = m.status === "MODEL_UNAVAILABLE";
        return `<article class="msg msg-agent" style="cursor:default">
          <div class="msg-agent-head">
            <span class="msg-agent-title">${esc(m.title || "分析未完成")}</span>
            <span class="sem-status" data-tone="bad">${esc(STATE_LABELS[m.status] || m.status || "失败")}</span>
          </div>
          <div class="msg-agent-body md-body">${renderMarkdown(m.text)}</div>
          ${needConfig ? `<div class="msg-agent-foot"><button type="button" class="text-action" data-open-llm-modal="true">打开模型配置</button></div>` : ""}
        </article>`;
      }
      const isActive = Boolean(m.runId && m.runId === sess.activeRunId);
      const canFollowup = Boolean(m.runId && !m.harnessMode && appState.system?.llm_configured && (m.status === "SUCCESS" || m.status === "PARTIAL"));
      return `
        <article class="msg msg-agent ${isActive ? "is-active" : ""}" data-run-card="${esc(m.runId || "")}">
          <div class="msg-agent-head">
            <span class="msg-agent-title">${esc(m.title || "分析结果")}</span>
            ${m.status && m.status !== "SUCCESS" ? `<span class="sem-status" data-tone="${statusTone(m.status)}">${esc(STATE_LABELS[m.status] || m.status)}</span>` : ""}
          </div>
          <div class="msg-agent-body md-body">${renderMarkdown(m.text)}</div>
          ${canFollowup ? `
          <div class="msg-agent-foot">
            <button type="button" class="text-action" data-followup-run="${esc(m.runId)}">继续追问</button>
          </div>` : ""}
        </article>
      `;
    }).join("");
    feed.scrollTop = feed.scrollHeight;
  }

  syncFollowupBar();
}

function syncFollowupBar() {
  const sess = store.active();
  if (!sess.followupRunId) {
    $("followup-bar").hidden = true;
    return;
  }
  const rec = appState.runsCache.get(sess.followupRunId);
  const title = rec ? (rec.tasks || []).map((t) => t.title).join(" + ") : "当前分析";
  $("followup-target").textContent = title;
  $("followup-bar").hidden = false;
}

async function fetchRunRecord(runId) {
  if (!runId) return null;
  if (appState.runsCache.has(runId)) return appState.runsCache.get(runId);
  try {
    const rec = await apiJson(`/api/agent/runs/${encodeURIComponent(runId)}`);
    appState.runsCache.set(runId, rec);
    return rec;
  } catch {
    return null;
  }
}

async function syncActiveSessionView() {
  renderSessionList();
  renderChatStream();
  const sess = store.active();
  if (sess.activeRunId) {
    const rec = await fetchRunRecord(sess.activeRunId);
    if (rec) {
      appState.activeSubtaskIdx = 0;
      appState.activeView = "result";
      renderCanvasForRecord(rec);
      return;
    }
  }
  renderOverview();
}

/* ---------- Column 3: Canvas Rendering ---------- */
function renderOverview() {
  runCleanups();
  const sys = appState.system;
  if (!sys) return;
  $("canvas-title").textContent = "数据与图谱总览";
  setCanvasStatus(sys.status === "READY" ? "READY" : "DEGRADED");
  setCanvasInfo("训练数据按评分时间划分。评测和查询使用同一个训练截止日期。");
  $("canvas-tabs").hidden = true;
  $("subtask-bar").hidden = true;
  $("download-report").hidden = sys.cleaning?.status !== "READY";
  if (sys.cleaning?.status === "READY") {
    $("download-report").href = "/api/cleaning/report/download";
  }
  $("canvas-body").innerHTML = renderOverviewHtml(sys);
  mountOverviewInteractive(sys, {
    genreLabel,
    onEntityClick: openEntityDrawer,
    registerCleanup,
  });
}

function renderHarnessCanvas(record) {
  runCleanups();
  $("canvas-title").textContent = record.mode === "ptc" ? "PTC 模式运行结果" : "标准模式运行结果";
  setCanvasStatus("SUCCESS");
  setCanvasInfo(`模型 ${record.model || "-"}`);
  $("canvas-tabs").hidden = true;
  $("download-report").hidden = true;
  $("subtask-bar").hidden = true;

  const usage = record.token_usage || {};
  const ctx = record.context_profile || {};
  const blocks = record.ptc_blocks || [];
  const events = record.tool_events || [];

  const blocksHtml = blocks.length
    ? blocks.map((blk, idx) => `
      <details class="ptc-code-card">
        <summary class="ptc-code-summary">
          <span class="ptc-code-title">${esc(blk.description || `批量分析 ${idx + 1}`)}</span>
          <span class="ptc-code-meta num">调用 ${blk.sub_call_count} 次 · ${blk.elapsed_seconds} 秒</span>
        </summary>
        <div class="ptc-code-body">
          <div class="ptc-sub-label">TypeScript 程序源码</div>
          <pre class="ptc-pre"><code>${esc(blk.code || "")}</code></pre>
          ${(blk.sub_calls || []).length ? `
            <div class="ptc-sub-label">内部原子工具调用（${blk.sub_calls.length} 次）</div>
            <table class="data-table">
              <thead><tr><th>工具</th><th>参数</th><th>耗时</th><th>原始结果字符</th><th>状态</th></tr></thead>
              <tbody>
                ${blk.sub_calls.map((sc) => `
                  <tr>
                    <td class="mono">${esc(sc.tool_name)}</td>
                    <td class="mono">${esc(JSON.stringify(sc.arguments || {}))}</td>
                    <td class="num">${sc.elapsed_seconds}s</td>
                    <td class="num">${fmt(sc.raw_result_chars)}</td>
                    <td><span class="sem-status" data-tone="${sc.ok ? "ok" : "bad"}">${sc.ok ? "成功" : "异常"}</span></td>
                  </tr>
                `).join("")}
              </tbody>
            </table>
          ` : ""}
          <div class="ptc-sub-label">回传模型摘要</div>
          <pre class="ptc-pre ptc-pre-compact"><code>${esc(blk.output_for_model || "")}</code></pre>
        </div>
      </details>
    `).join("")
    : events.length
      ? `<div class="canvas-card"><table class="data-table">
          <thead><tr><th>轮次</th><th>工具</th><th>参数</th><th>耗时</th><th>回传字符</th></tr></thead>
          <tbody>
            ${events.map((ev) => `
              <tr>
                <td class="num">${ev.turn}</td>
                <td class="mono">${esc(ev.tool_name)}</td>
                <td class="mono">${esc(JSON.stringify(ev.arguments || {}))}</td>
                <td class="num">${ev.elapsed_seconds}s</td>
                <td class="num">${fmt(ev.returned_to_model_chars)}</td>
              </tr>
            `).join("")}
          </tbody>
        </table></div>`
      : "";

  $("canvas-body").innerHTML = `
    <section class="kpi-strip">
      <div class="kpi-card"><span class="kpi-label">总 Token</span><strong class="kpi-value num">${fmt(usage.total_tokens || 0)}</strong></div>
      <div class="kpi-card"><span class="kpi-label">输入 Token</span><strong class="kpi-value num">${fmt(usage.prompt_tokens || 0)}</strong></div>
      <div class="kpi-card"><span class="kpi-label">输出 Token</span><strong class="kpi-value num">${fmt(usage.completion_tokens || 0)}</strong></div>
      <div class="kpi-card"><span class="kpi-label">模型请求 / 业务调用</span><strong class="kpi-value num">${record.llm_request_count || 0} / ${record.actual_tool_call_count || 0}</strong></div>
      <div class="kpi-card"><span class="kpi-label">上下文压缩比</span><strong class="kpi-value num">${Math.round((ctx.context_compression_ratio || 0) * 100)}%</strong></div>
    </section>
    ${blocksHtml}
  `;
}

function renderCanvasForRecord(record) {
  runCleanups();
  if (!record) {
    renderOverview();
    return;
  }
  if (record.is_harness_run) {
    renderHarnessCanvas(record);
    return;
  }
  const tasks = record.tasks || [];
  if (!tasks.length) {
    renderOverview();
    return;
  }
  if (appState.activeSubtaskIdx >= tasks.length) appState.activeSubtaskIdx = 0;
  const block = tasks[appState.activeSubtaskIdx];

  $("canvas-title").textContent = block.title || "分析结果";
  setCanvasStatus(block.status);
  setCanvasInfo((block.limitations || [])[0] || "");
  $("canvas-tabs").hidden = false;
  $("canvas-tabs").querySelectorAll("button[role='tab']").forEach((btn) => {
    btn.setAttribute("aria-selected", String(btn.dataset.view === appState.activeView));
  });
  $("download-report").hidden = false;
  $("download-report").href = `/api/agent/runs/${encodeURIComponent(record.run_id)}/download`;

  const subBar = $("subtask-bar");
  if (tasks.length > 1) {
    subBar.hidden = false;
    subBar.innerHTML = tasks.map((t, idx) => `
      <button type="button" role="tab" aria-selected="${idx === appState.activeSubtaskIdx}" data-subtask-idx="${idx}">
        ${esc(t.title)}
      </button>
    `).join("");
  } else {
    subBar.hidden = true;
  }

  const body = $("canvas-body");
  if (appState.activeView === "compare") {
    body.innerHTML = renderCompareHtml(block, genreLabel);
    return;
  }
  if (appState.activeView === "provenance") {
    body.innerHTML = renderProvenanceHtml(record, block, appState.system);
    return;
  }

  if (block.status !== "SUCCESS" && block.status !== "PARTIAL") {
    body.innerHTML = `<div class="alert-strip" data-tone="bad">${esc(STATE_LABELS[block.status] || block.status)}：${esc(block.reason || "分析未完成")}</div>`;
    return;
  }

  if (block.task === "cleaning") {
    if (block.table_filter && block.table_filter !== "all") {
      appState.cleaningTable = block.table_filter;
    }
    body.innerHTML = renderCleaningHtml(block, appState.cleaningTable, genreLabel);
  } else if (block.task === "classification") {
    body.innerHTML = renderClassificationHtml(block, genreLabel);
  } else if (block.task === "clustering") {
    body.innerHTML = renderClusteringHtml(block);
    mountClusteringInteractive(block, { onEntityClick: openEntityDrawer, registerCleanup });
  } else if (block.task === "reduction") {
    body.innerHTML = renderReductionHtml(block);
    mountReductionInteractive(record, block, { onEntityClick: openEntityDrawer, registerCleanup });
  } else if (block.task === "recommend") {
    body.innerHTML = renderRecommendHtml(block, genreLabel);
    mountRecommendInteractive(block, { genreLabel, onEntityClick: openEntityDrawer, registerCleanup });
  } else if (block.task === "community") {
    body.innerHTML = renderCommunityHtml(block);
    mountCommunityInteractive(block, { genreLabel, onEntityClick: openEntityDrawer, registerCleanup });
  } else if (block.task === "link") {
    body.innerHTML = renderLinkHtml(block);
    mountLinkInteractive(block, { genreLabel, onEntityClick: openEntityDrawer, registerCleanup });
  }
}

/* ---------- Parameter Form ---------- */
function syncToolForm() {
  const task = $("f-task").value;
  const algs = TASK_ALGS[task] || [];
  if (task === "cleaning") {
    $("wrap-alg").hidden = true;
  } else {
    $("wrap-alg").hidden = false;
    $("f-alg").innerHTML = `<option value="">双算法对照（默认）</option>` +
      algs.map((a) => `<option value="${esc(a)}">${esc(ALG_LABELS[a] || a)}</option>`).join("");
  }

  const linkKind = $("f-link-kind").value;
  $("wrap-table").hidden = task !== "cleaning";
  $("wrap-link-kind").hidden = task !== "link";
  $("wrap-user-id").hidden = !(task === "classification" || task === "recommend" || (task === "link" && linkKind === "user_id"));
  $("wrap-user-ids").hidden = !(task === "clustering" || task === "reduction");
  $("wrap-movie-id").hidden = !(task === "classification" || task === "community" || (task === "link" && linkKind === "movie_id"));
  $("wrap-genre").hidden = !(task === "link" && linkKind === "genre");
  $("wrap-count").hidden = !(task === "recommend" || task === "link");
  $("wrap-exclude").hidden = task !== "recommend";
  $("wrap-communities").hidden = task !== "community";
  $("wrap-community-id").hidden = task !== "community";
  $("wrap-k").hidden = !(task === "clustering" || task === "reduction");
  $("wrap-dims").hidden = task !== "reduction";
  $("wrap-damping").hidden = task !== "link";
  $("wrap-steps").hidden = task !== "link";
  $("tool-form-error").textContent = "";
}

function buildToolPayload() {
  const task = $("f-task").value;
  const payload = { task };
  const alg = $("f-alg").value;
  if (task !== "cleaning" && alg) payload.algorithm = alg;

  const posInt = (id) => {
    const raw = $(id).value.trim();
    if (!raw) return null;
    const n = Number(raw);
    return Number.isInteger(n) && n > 0 ? n : NaN;
  };
  const intList = (id) => {
    const raw = $(id).value.trim();
    if (!raw) return null;
    const vals = raw.split(/[\s,，、]+/).filter(Boolean).map(Number);
    if (!vals.length || vals.some((x) => !Number.isInteger(x) || x <= 0)) return NaN;
    return vals;
  };

  if (task === "cleaning") {
    payload.table = $("f-table").value;
  } else if (task === "classification") {
    const uid = posInt("f-user-id");
    const mid = posInt("f-movie-id");
    if (!uid || Number.isNaN(uid) || !mid || Number.isNaN(mid)) {
      throw new Error("请输入有效的正整数用户编号与电影编号");
    }
    payload.user_id = uid;
    payload.movie_id = mid;
  } else if (task === "clustering") {
    const uids = intList("f-user-ids");
    if (!uids || Number.isNaN(uids)) throw new Error("请输入至少一个有效的正整数用户编号");
    payload.user_ids = uids;
    const k = posInt("f-k");
    if (Number.isNaN(k)) throw new Error("聚类数 k 须为正整数");
    if (k) payload.n_clusters = k;
  } else if (task === "reduction") {
    const uids = intList("f-user-ids");
    if (Number.isNaN(uids)) throw new Error("用户编号列表格式有误");
    if (uids) payload.user_ids = uids;
    const dims = posInt("f-dims");
    if (Number.isNaN(dims)) throw new Error("目标维数须为正整数");
    if (dims) payload.dimensions = dims;
    const k = posInt("f-k");
    if (Number.isNaN(k)) throw new Error("聚类数 k 须为正整数");
    if (k) payload.n_clusters = k;
  } else if (task === "recommend") {
    const uid = posInt("f-user-id");
    if (!uid || Number.isNaN(uid)) throw new Error("请输入有效的正整数用户编号");
    payload.user_id = uid;
    const cnt = posInt("f-count");
    if (cnt && !Number.isNaN(cnt)) payload.count = cnt;
    const excl = $("f-exclude").value;
    if (excl) payload.exclude_genres = [excl];
  } else if (task === "community") {
    const mid = posInt("f-movie-id");
    if (Number.isNaN(mid)) throw new Error("电影编号须为正整数");
    if (mid) payload.movie_id = mid;
    const cidRaw = $("f-community-id").value.trim();
    if (cidRaw !== "") {
      const cid = Number(cidRaw);
      if (!Number.isInteger(cid) || cid < 0) throw new Error("社区编号须为非负整数");
      payload.community_id = cid;
    }
    const groups = posInt("f-communities");
    if (Number.isNaN(groups)) throw new Error("社区数须为正整数");
    if (groups) payload.communities = groups;
  } else if (task === "link") {
    const kind = $("f-link-kind").value;
    if (kind === "movie_id") {
      const mid = posInt("f-movie-id");
      if (!mid || Number.isNaN(mid)) throw new Error("请输入有效的电影编号");
      payload.movie_id = mid;
    } else if (kind === "user_id") {
      const uid = posInt("f-user-id");
      if (!uid || Number.isNaN(uid)) throw new Error("请输入有效的用户编号");
      payload.user_id = uid;
    } else if (kind === "genre") {
      payload.genre = $("f-genre").value;
    }
    const cnt = posInt("f-count");
    if (cnt && !Number.isNaN(cnt)) payload.count = cnt;
    const damp = $("f-damping").value.trim();
    if (damp) payload.damping = Number(damp);
    const steps = posInt("f-steps");
    if (steps && !Number.isNaN(steps)) payload.steps = steps;
  }
  return payload;
}

function describeToolPayload(payload) {
  const parts = [];
  const taskLabel = {
    cleaning: "数据清洗与质量评估",
    classification: "高分评分预测",
    clustering: "用户偏好分群",
    reduction: "用户画像降维",
    recommend: "电影个性化推荐",
    community: "电影社区发现",
    link: "电影链接分析",
  }[payload.task] || payload.task;
  parts.push(taskLabel);
  if (payload.user_id) parts.push(`用户 #${payload.user_id}`);
  if (payload.user_ids?.length) parts.push(`用户 ${payload.user_ids.map((x) => "#" + x).join("、")}`);
  if (payload.movie_id) parts.push(`电影 #${payload.movie_id}`);
  if (payload.genre) parts.push(`类型 ${genreLabel(payload.genre)}`);
  if (payload.exclude_genres?.length) parts.push(`排除 ${payload.exclude_genres.map(genreLabel).join("、")}`);
  return parts.join(" · ");
}

/* ---------- Execute Analysis & Followup ---------- */
function setBusy(flag) {
  appState.busy = flag;
  $("send-btn").disabled = flag;
  $("run-tool-btn").disabled = flag;
}

function appendPendingIndicator(text) {
  const feed = $("chat-feed");
  const welcome = $("welcome-view");
  if (welcome) welcome.remove();
  const node = document.createElement("article");
  node.className = "msg msg-agent";
  node.id = "pending-agent-card";
  node.innerHTML = `<div class="msg-pending">${esc(text)}</div>`;
  feed.appendChild(node);
  feed.scrollTop = feed.scrollHeight;
  return node;
}

async function runAnalysis({ payload, userDisplayText }) {
  if (appState.busy) return;
  const seq = ++appState.requestSeq;
  setBusy(true);

  const sess = store.active();
  const isFollowup = Boolean(!payload.task && sess.followupRunId);
  store.appendMessage({ role: "user", text: userDisplayText });
  renderSessionList();
  renderChatStream();
  const pendingEl = appendPendingIndicator(isFollowup ? "正在结合已登记证据生成追问回答..." : "正在运行大数据分析与图谱计算...");

  try {
    if (isFollowup) {
      const data = await apiJson(`/api/agent/runs/${encodeURIComponent(sess.followupRunId)}/ask`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question: payload.question }),
      });
      if (seq !== appState.requestSeq) return;
      pendingEl.remove();
      store.appendMessage({
        role: "agent",
        title: "追问回答",
        status: "SUCCESS",
        text: data.answer,
        runId: sess.followupRunId,
      });
      renderSessionList();
      renderChatStream();
    } else if (!payload.task && appState.toolMode === "ptc") {
      const record = await apiJson("/api/harness/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          prompt: payload.question,
          mode: "ptc",
          scope: "platform",
        }),
      });
      if (seq !== appState.requestSeq) return;
      pendingEl.remove();
      record.is_harness_run = true;
      appState.runsCache.set(record.run_id, record);
      store.appendMessage({
        role: "agent",
        title: "PTC 程序化分析结果",
        status: "SUCCESS",
        text: record.answer || "分析已完成。",
        runId: record.run_id,
        harnessMode: "ptc",
        tokenUsage: record.token_usage,
        toolCalls: record.actual_tool_call_count,
      });
      store.setActiveRun(record.run_id);
      renderSessionList();
      renderChatStream();
      renderHarnessCanvas(record);
      if (window.innerWidth <= 960) switchMobilePane("canvas");
    } else {
      const body = { ...payload };
      if (!body.task && Object.keys(sess.contextEntities || {}).length) {
        body.context = sess.contextEntities;
      }
      const record = await apiJson("/api/agent/runs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (seq !== appState.requestSeq) return;
      pendingEl.remove();
      appState.runsCache.set(record.run_id, record);
      const titles = (record.tasks || []).map((t) => t.title).join(" + ") || "分析结果";
      store.appendMessage({
        role: "agent",
        title: titles,
        status: record.status,
        text: record.answer || record.reason || "分析已完成。",
        runId: record.run_id,
      });
      store.setActiveRun(record.run_id, record.context_entities);
      appState.activeSubtaskIdx = 0;
      appState.activeView = "result";
      renderSessionList();
      renderChatStream();
      renderCanvasForRecord(record);
      loadRecentRuns();
      if (window.innerWidth <= 960) switchMobilePane("canvas");
    }
  } catch (err) {
    if (seq !== appState.requestSeq) return;
    pendingEl.remove();
    store.appendMessage({
      role: "error",
      title: err.apiStatus === "MODEL_UNAVAILABLE" ? "未配置大模型密钥" : "执行失败",
      status: err.apiStatus || "FAILED",
      text: err.message,
    });
    renderChatStream();
  } finally {
    if (seq === appState.requestSeq) setBusy(false);
  }
}

function setOverlay(id, open) {
  const dialog = $(id);
  const backdrop = $(`${id}-backdrop`);
  dialog.toggleAttribute("data-open", open);
  dialog.inert = !open;
  backdrop.toggleAttribute("data-open", open);
}

function openOverlay(id, opener, initialFocus) {
  if (appState.overlay !== id) {
    appState.overlayOpener = opener || document.activeElement;
    appState.overlay = id;
  }
  setOverlay(id, true);
  $(initialFocus).focus({ preventScroll: true });
  document.querySelectorAll(".topbar, .mobile-switch, .studio-layout").forEach((el) => { el.inert = true; });
}

function closeOverlay(id) {
  if (appState.overlay !== id) return;
  const opener = appState.overlayOpener;
  appState.overlay = null;
  appState.overlayOpener = null;
  document.querySelectorAll(".topbar, .mobile-switch, .studio-layout").forEach((el) => { el.inert = false; });
  setOverlay(id, false);
  const fallback = $(id === "drawer" ? "open-entity-drawer" : "open-llm-modal");
  const target = opener?.getClientRects().length && opener.tabIndex >= 0
    ? opener
    : opener?.querySelector("canvas[tabindex]") || opener?.querySelector("button:not([disabled])") || fallback;
  target.focus({ preventScroll: true });
  if (document.activeElement !== target) fallback.focus({ preventScroll: true });
}

/* ---------- Entity and Layer Drawer ---------- */
function openDrawer(title, { showSearch = false, opener = null } = {}) {
  const request = ++appState.drawerRequest;
  if (appState.drawerCleanup) { appState.drawerCleanup(); appState.drawerCleanup = null; }
  $("drawer-title").textContent = title;
  $("drawer-search").hidden = !showSearch;
  openOverlay("drawer", opener, showSearch ? "e-id" : "close-drawer");
  return request;
}

function closeDrawer() {
  ++appState.drawerRequest;
  if (appState.drawerCleanup) { appState.drawerCleanup(); appState.drawerCleanup = null; }
  closeOverlay("drawer");
}

function openLayerDrawer(layer, opener) {
  const sys = appState.system;
  if (!sys) return;
  const titles = { cleaning: "数据清洗", analytics: "用户模型", graph: "电影知识图谱" };
  openDrawer(titles[layer], { opener });
  const info = sys[layer] || {};
  if (info.status !== "READY") {
    $("drawer-body").innerHTML = `<div class="alert-strip" data-tone="bad">${esc(STATE_LABELS[info.status] || info.status)}：${esc(info.reason || "前置产物缺失或版本不一致")}</div>`;
    return;
  }

  if (layer === "cleaning") {
    $("drawer-body").innerHTML = `
      <div class="drawer-section">
        <h3>版本与执行信息</h3>
        <dl class="kv-grid">
          <dt>数据版本</dt><dd><span class="code-inline">${esc(info.data_version)}</span></dd>
          <dt>规则与指标</dt><dd><span class="code-inline">${esc(info.rule_version)} / ${esc(info.metric_version)}</span></dd>
          <dt>清洗与校验批次</dt><dd class="num">${fmt(info.job_count)} 次</dd>
          <dt>综合质量分</dt><dd class="num">${fmt(info.dataset_composite?.raw, 2)} → ${fmt(info.dataset_composite?.clean, 2)}</dd>
        </dl>
      </div>
      <div class="drawer-section">
        <h3>快捷分析</h3>
        <div class="quick-actions">
          <button type="button" class="primary-btn" data-drawer-run='{"task":"cleaning","table":"all"}'>打开完整清洗报告</button>
        </div>
      </div>
    `;
  } else if (layer === "analytics") {
    $("drawer-body").innerHTML = `
      <div class="drawer-section">
        <h3>模型版本与离线基线</h3>
        <dl class="kv-grid">
          <dt>模型版本</dt><dd><span class="code-inline">${esc(info.model_version)}</span></dd>
          <dt>合格分群用户</dt><dd class="num">${fmt(info.counts?.profile_users)} 人</dd>
          <dt>分类 ROC-AUC</dt><dd class="num">逻辑回归 ${fmt(info.classification?.logistic_regression?.test_metrics?.roc_auc, 4)} · 决策树 ${fmt(info.classification?.decision_tree?.test_metrics?.roc_auc, 4)}</dd>
          <dt>聚类轮廓系数</dt><dd class="num">K-Means ${fmt(info.clustering?.kmeans?.metrics?.silhouette, 4)} · DBSCAN ${fmt(info.clustering?.dbscan?.metrics?.silhouette, 4)}</dd>
          <dt>降维解释方差</dt><dd class="num">PCA ${fmt(info.reduction?.pca?.explained_variance, 4)} · SVD ${fmt(info.reduction?.truncated_svd?.explained_variance, 4)}</dd>
        </dl>
      </div>
      <div class="drawer-section">
        <h3>适用局限</h3>
        <ul class="limitation-list">${(info.limitations || []).map((x) => `<li>${esc(x)}</li>`).join("")}</ul>
      </div>
    `;
  } else {
    $("drawer-body").innerHTML = `
      <div class="drawer-section">
        <h3>图谱版本与规模</h3>
        <dl class="kv-grid">
          <dt>图谱版本</dt><dd><span class="code-inline">${esc(info.graph_version)}</span></dd>
          <dt>实体总数</dt><dd class="num">用户 ${fmt(info.entities?.users)} · 电影 ${fmt(info.entities?.movies)} · 类型 ${fmt(info.entities?.genres)}</dd>
          <dt>关系总数</dt><dd class="num">评分 ${fmt(info.relations?.RATED)} · 类型 ${fmt(info.relations?.IN_GENRE)} · 电影投影 ${fmt(info.relations?.MOVIE_SIMILARITY)}</dd>
          <dt>一致性校验</dt><dd><span class="sem-status" data-tone="ok">全部 7 项通过（最大时间戳 ≤ T1）</span></dd>
        </dl>
      </div>
      <div class="drawer-section">
        <h3>适用局限</h3>
        <ul class="limitation-list">${(info.limitations || []).map((x) => `<li>${esc(x)}</li>`).join("")}</ul>
      </div>
    `;
  }
}

async function openEntityDrawer(kind, id, opener) {
  const request = openDrawer("实体档案", { showSearch: true, opener });
  $("e-kind").value = kind;
  $("e-id").value = id;
  syncEntityPlaceholder();
  if (!id) {
    $("drawer-body").replaceChildren();
    return;
  }
  $("drawer-body").innerHTML = `<div class="loading-state">正在查询档案…</div>`;
  try {
    const data = await apiJson(`/api/agent/entity/${encodeURIComponent(kind)}/${encodeURIComponent(id)}`);
    if (request !== appState.drawerRequest) return;
    $("drawer-body").innerHTML = renderEntityHtml(kind, data, genreLabel);
    if (kind === "movie") {
      appState.drawerCleanup = mountDrawerMovieGraph(data, { genreLabel, onEntityClick: openEntityDrawer });
    }
  } catch (err) {
    if (request !== appState.drawerRequest) return;
    $("drawer-body").innerHTML = `<div class="alert-strip" data-tone="bad">${esc(err.message)}</div>`;
  }
}

function syncEntityPlaceholder() {
  $("e-id").placeholder = { movie: "输入电影编号，如 1", user: "输入用户编号，如 344", genre: "输入英文类型，如 Action" }[$("e-kind").value];
}

/* ---------- LLM Config Modal ---------- */
function applyLlmModalStatus(cfg) {
  const stateEl = $("llm-modal-state");
  const srcEl = $("llm-modal-source");
  if (cfg.configured) {
    stateEl.textContent = "模型密钥已配置";
    stateEl.dataset.tone = "ok";
    srcEl.textContent = cfg.key_source === "env" ? "来自环境变量" : "保存在本机";
  } else {
    stateEl.textContent = "未配置密钥";
    stateEl.dataset.tone = "warn";
    srcEl.textContent = "可先通过参数运行分析";
  }
  $("clear-llm-key-btn").hidden = cfg.key_source !== "runtime";
  $("cfg-api-key").placeholder = cfg.configured
    ? "留空可保留当前密钥"
    : "输入 DeepSeek 或兼容接口密钥";
}

function setLlmFeedback(msg, tone = "") {
  const box = $("llm-modal-feedback");
  if (!msg) {
    box.hidden = true;
    box.textContent = "";
    box.removeAttribute("data-tone");
  } else {
    box.hidden = false;
    box.textContent = msg;
    if (tone) box.dataset.tone = tone;
    else box.removeAttribute("data-tone");
  }
}

async function openLlmModal(opener) {
  const request = ++appState.configRequest;
  setLlmFeedback("");
  $("cfg-api-key").value = "";
  $("cfg-api-key").type = "password";
  $("toggle-key-vis").textContent = "显示";
  openOverlay("llm-modal", opener, "cfg-api-key");
  try {
    const cfg = await apiJson("/api/llm/config");
    if (request !== appState.configRequest) return;
    $("cfg-model").value = cfg.model || "deepseek-flash";
    $("cfg-endpoint").value = cfg.endpoint || "https://api.deepseek.com/chat/completions";
    applyLlmModalStatus(cfg);
  } catch (err) {
    if (request === appState.configRequest) setLlmFeedback(err.message, "bad");
  }
}

function closeLlmModal() {
  ++appState.configRequest;
  closeOverlay("llm-modal");
}

function setParamsOpen(open) {
  const toggle = $("toggle-params");
  const panel = $("param-drawer");
  if (!open && panel.contains(document.activeElement)) toggle.focus({ preventScroll: true });
  toggle.setAttribute("aria-expanded", String(open));
  panel.toggleAttribute("data-open", open);
  panel.inert = !open;
}

const mobileStudio = window.matchMedia("(max-width: 960px)");

function syncStudioVisibility() {
  const layout = $("studio-layout");
  const presenting = layout.classList.contains("present-mode");
  const collapsed = layout.classList.contains("sidebar-collapsed");
  $("session-rail").inert = !mobileStudio.matches && (presenting || collapsed);
  document.querySelector(".chat-pane").inert = !mobileStudio.matches && presenting;
  $("toggle-sidebar").setAttribute("aria-expanded", String(!presenting && !collapsed));
  $("toggle-sidebar").title = presenting || collapsed ? "展开会话栏" : "收起会话栏";
  $("toggle-present").setAttribute("aria-pressed", String(presenting));
  $("toggle-present").querySelector("span").textContent = presenting ? "退出演示" : "演示画布";
}

/* ---------- Responsive Mobile Switch ---------- */
function switchMobilePane(pane) {
  $("studio-layout").dataset.activePane = pane;
  document.querySelectorAll(".mobile-switch button").forEach((btn) => {
    btn.setAttribute("aria-selected", String(btn.dataset.pane === pane));
  });
}

/* ---------- Event Binding ---------- */
function bindEvents() {
  // Sidebar collapse & Presentation mode
  $("toggle-sidebar").addEventListener("click", () => {
    const layout = $("studio-layout");
    if (layout.classList.contains("present-mode")) layout.classList.remove("present-mode", "sidebar-collapsed");
    else layout.classList.toggle("sidebar-collapsed");
    syncStudioVisibility();
  });

  $("toggle-present").addEventListener("click", () => {
    const layout = $("studio-layout");
    layout.classList.toggle("present-mode");
    syncStudioVisibility();
  });
  mobileStudio.addEventListener("change", syncStudioVisibility);

  // Topbar lineage nodes
  document.querySelectorAll(".lineage-node").forEach((btn) => {
    btn.addEventListener("click", () => openLayerDrawer(btn.dataset.layer, btn));
  });

  $("open-llm-modal").addEventListener("click", (evt) => openLlmModal(evt.currentTarget));
  $("close-llm-modal").addEventListener("click", closeLlmModal);
  $("llm-modal-backdrop").addEventListener("click", closeLlmModal);
  $("toggle-key-vis").addEventListener("click", () => {
    const inp = $("cfg-api-key");
    const show = inp.type === "password";
    inp.type = show ? "text" : "password";
    $("toggle-key-vis").textContent = show ? "隐藏" : "显示";
  });

  $("test-llm-btn").addEventListener("click", async () => {
    setLlmFeedback("正在测试模型连通性...");
    $("test-llm-btn").disabled = true;
    try {
      const res = await apiJson("/api/llm/test", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          api_key: $("cfg-api-key").value.trim() || null,
          model: $("cfg-model").value.trim() || null,
          endpoint: $("cfg-endpoint").value.trim() || null,
        }),
      });
      setLlmFeedback(`连接成功（模型 ${res.model}，延迟 ${res.latency_ms} ms）`);
    } catch (err) {
      setLlmFeedback(`连接失败：${err.message}`, "bad");
    } finally {
      $("test-llm-btn").disabled = false;
    }
  });

  $("clear-llm-key-btn").addEventListener("click", async () => {
    $("clear-llm-key-btn").disabled = true;
    try {
      const cfg = await apiJson("/api/llm/config", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ clear_key: true }),
      });
      appState.system.llm = cfg;
      appState.system.llm_configured = Boolean(cfg.configured);
      applyLlmModalStatus(cfg);
      updateTopLineage();
      renderChatStream();
      setLlmFeedback("已清除本地保存的 API Key。");
    } catch (err) {
      setLlmFeedback(err.message, "bad");
    } finally {
      $("clear-llm-key-btn").disabled = false;
    }
  });

  $("llm-config-form").addEventListener("submit", async (evt) => {
    evt.preventDefault();
    setLlmFeedback("");
    $("save-llm-btn").disabled = true;
    try {
      const payload = {
        model: $("cfg-model").value.trim(),
        endpoint: $("cfg-endpoint").value.trim(),
      };
      const keyVal = $("cfg-api-key").value.trim();
      if (keyVal) payload.api_key = keyVal;
      const cfg = await apiJson("/api/llm/config", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      appState.system.llm = cfg;
      appState.system.llm_configured = Boolean(cfg.configured);
      $("cfg-api-key").value = "";
      applyLlmModalStatus(cfg);
      updateTopLineage();
      renderChatStream();
      setLlmFeedback("配置已保存并立即生效。");
    } catch (err) {
      setLlmFeedback(err.message, "bad");
    } finally {
      $("save-llm-btn").disabled = false;
    }
  });

  $("open-entity-drawer").addEventListener("click", (evt) => openEntityDrawer("movie", "", evt.currentTarget));
  $("close-drawer").addEventListener("click", closeDrawer);
  $("drawer-backdrop").addEventListener("click", closeDrawer);
  document.addEventListener("keydown", (evt) => {
    const overlay = appState.overlay;
    if (evt.key === "Tab" && overlay) {
      const stops = [...$(overlay).querySelectorAll("button, input, select, textarea, a[href], summary, [tabindex]")]
        .filter((el) => !el.disabled && el.tabIndex >= 0 && el.checkVisibility({ visibilityProperty: true }));
      const first = stops[0];
      const last = stops.at(-1);
      if (evt.shiftKey ? document.activeElement === first : document.activeElement === last) {
        evt.preventDefault();
        (evt.shiftKey ? last : first)?.focus();
      }
    }
    if (evt.key === "Escape") {
      if (overlay === "llm-modal") closeLlmModal();
      else if (overlay === "drawer") closeDrawer();
      else if ($("param-drawer").hasAttribute("data-open") && $("toggle-params").getClientRects().length) {
        setParamsOpen(false);
        $("toggle-params").focus({ preventScroll: true });
      }
      else if ($("studio-layout").classList.contains("present-mode")) {
        $("studio-layout").classList.remove("present-mode");
        syncStudioVisibility();
        $("toggle-present").focus({ preventScroll: true });
      }
    }
  });

  // Mobile switch
  document.querySelectorAll(".mobile-switch button").forEach((btn) => {
    btn.addEventListener("click", () => switchMobilePane(btn.dataset.pane));
  });

  // Left rail: Session management
  $("new-session-btn").addEventListener("click", () => {
    store.create();
    syncActiveSessionView();
    if (window.innerWidth <= 960) switchMobilePane("chat");
  });

  $("session-search").addEventListener("input", (evt) => {
    appState.sessionFilter = evt.target.value;
    renderSessionList();
  });

  $("session-list").addEventListener("click", (evt) => {
    const renameBtn = evt.target.closest("[data-rename-session]");
    if (renameBtn) {
      const sid = renameBtn.dataset.renameSession;
      const cur = store.sessions.find((s) => s.id === sid);
      const next = window.prompt("重命名分析会话", cur?.title || "");
      if (next !== null) {
        store.rename(sid, next);
        renderSessionList();
        $("active-session-title").textContent = store.active().title;
      }
      return;
    }
    const delBtn = evt.target.closest("[data-delete-session]");
    if (delBtn) {
      store.remove(delBtn.dataset.deleteSession);
      syncActiveSessionView();
      return;
    }
    const selBtn = evt.target.closest("[data-select-session]");
    if (selBtn) {
      store.select(selBtn.dataset.selectSession);
      syncActiveSessionView();
      if (window.innerWidth <= 960) switchMobilePane("chat");
    }
  });

  $("capability-nav").addEventListener("click", (evt) => {
    const btn = evt.target.closest("[data-quick-task]");
    if (!btn || btn.disabled) return;
    const task = btn.dataset.quickTask;
    for (const grp of CAPABILITY_GROUPS) {
      const found = grp.items.find((x) => x.task === task);
      if (found) {
        $("f-task").value = task;
        syncToolForm();
        setParamsOpen(false);
        runAnalysis({ payload: found.payload, userDisplayText: describeToolPayload(found.payload) });
        return;
      }
    }
  });

  $("saved-run-list").addEventListener("click", async (evt) => {
    const btn = evt.target.closest("[data-open-saved-run]");
    if (!btn) return;
    const runId = btn.dataset.openSavedRun;
    const rec = await fetchRunRecord(runId);
    if (!rec) return;
    store.setActiveRun(runId, rec.context_entities);
    appState.activeSubtaskIdx = 0;
    appState.activeView = "result";
    renderCanvasForRecord(rec);
    renderChatStream();
    if (window.innerWidth <= 960) switchMobilePane("canvas");
  });

  $("go-overview-btn").addEventListener("click", () => {
    store.setActiveRun(null);
    renderChatStream();
    renderOverview();
    if (window.innerWidth <= 960) switchMobilePane("canvas");
  });

  // Center pane: Session clear & starters & run selection
  $("clear-session-btn").addEventListener("click", () => {
    store.clearActive();
    syncActiveSessionView();
  });

  $("chat-feed").addEventListener("click", async (evt) => {
    const openCfg = evt.target.closest("[data-open-llm-modal]");
    if (openCfg) {
      openLlmModal(openCfg);
      return;
    }
    const starterBtn = evt.target.closest("[data-starter]");
    if (starterBtn && !starterBtn.disabled) {
      const item = STARTERS[Number(starterBtn.dataset.starter)];
      if (item) {
        const useNl = Boolean(appState.system?.llm_configured);
        const payload = useNl ? { question: item.prompt } : item.payload;
        runAnalysis({ payload, userDisplayText: useNl ? item.prompt : describeToolPayload(item.payload) });
      }
      return;
    }
    const followBtn = evt.target.closest("[data-followup-run]");
    if (followBtn) {
      evt.stopPropagation();
      store.setFollowup(followBtn.dataset.followupRun);
      syncFollowupBar();
      $("chat-input").focus();
      return;
    }
    const card = evt.target.closest("[data-run-card]");
    if (card && card.dataset.runCard) {
      if (evt.target.closest("a.md-link")) return;
      const runId = card.dataset.runCard;
      const rec = await fetchRunRecord(runId);
      if (rec) {
        store.setActiveRun(runId);
        appState.activeSubtaskIdx = 0;
        appState.activeView = "result";
        renderChatStream();
        renderCanvasForRecord(rec);
        if (window.innerWidth <= 960) switchMobilePane("canvas");
      }
    }
  });

  // Composer & Parameter Drawer
  $("clear-followup").addEventListener("click", () => {
    store.setFollowup(null);
    syncFollowupBar();
  });

  $("toggle-params").addEventListener("click", () => {
    setParamsOpen(!$("param-drawer").hasAttribute("data-open"));
  });

  $("chat-mode-switch")?.addEventListener("click", (evt) => {
    const btn = evt.target.closest("button[data-mode]");
    if (!btn) return;
    appState.toolMode = btn.dataset.mode;
    $("chat-mode-switch").querySelectorAll("button[data-mode]").forEach((b) => {
      b.setAttribute("aria-checked", String(b === btn));
      b.tabIndex = b === btn ? 0 : -1;
    });
  });
  $("chat-mode-switch").addEventListener("keydown", (evt) => {
    if (!["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(evt.key)) return;
    evt.preventDefault();
    const next = $("chat-mode-switch").querySelector('button[aria-checked="false"]');
    next.click();
    next.focus();
  });

  $("f-task").addEventListener("change", syncToolForm);
  $("f-link-kind").addEventListener("change", syncToolForm);

  $("tool-form").addEventListener("submit", (evt) => {
    evt.preventDefault();
    $("tool-form-error").textContent = "";
    try {
      const payload = buildToolPayload();
      setParamsOpen(false);
      runAnalysis({ payload, userDisplayText: describeToolPayload(payload) });
    } catch (err) {
      $("tool-form-error").textContent = err.message;
    }
  });

  $("chat-form").addEventListener("submit", (evt) => {
    evt.preventDefault();
    const q = $("chat-input").value.trim();
    if (!q) return;
    $("chat-input").value = "";
    runAnalysis({ payload: { question: q }, userDisplayText: q });
  });

  $("chat-input").addEventListener("keydown", (evt) => {
    if (evt.key === "Enter" && !evt.shiftKey) {
      evt.preventDefault();
      $("chat-form").requestSubmit();
    }
  });

  // Canvas tabs, subtask bar, table switches, entity links
  $("canvas-tabs").addEventListener("click", async (evt) => {
    const btn = evt.target.closest("button[data-view]");
    if (!btn) return;
    appState.activeView = btn.dataset.view;
    const rec = await fetchRunRecord(store.active().activeRunId);
    if (rec) renderCanvasForRecord(rec);
  });

  $("subtask-bar").addEventListener("click", async (evt) => {
    const btn = evt.target.closest("button[data-subtask-idx]");
    if (!btn) return;
    appState.activeSubtaskIdx = Number(btn.dataset.subtaskIdx);
    appState.activeView = "result";
    const rec = await fetchRunRecord(store.active().activeRunId);
    if (rec) renderCanvasForRecord(rec);
  });

  $("canvas-body").addEventListener("click", async (evt) => {
    const tblBtn = evt.target.closest("[data-clean-table]");
    if (tblBtn) {
      appState.cleaningTable = tblBtn.dataset.cleanTable;
      const rec = await fetchRunRecord(store.active().activeRunId);
      if (rec) renderCanvasForRecord(rec);
      return;
    }
    const ent = evt.target.closest("[data-entity-kind]");
    if (ent) {
      openEntityDrawer(ent.dataset.entityKind, ent.dataset.entityId, ent);
    }
  });

  // Entity drawer form & actions
  $("e-kind").addEventListener("change", syncEntityPlaceholder);
  $("entity-search-form").addEventListener("submit", (evt) => {
    evt.preventDefault();
    const kind = $("e-kind").value;
    const id = $("e-id").value.trim();
    if (id) openEntityDrawer(kind, id, evt.submitter);
  });

  $("drawer-body").addEventListener("click", (evt) => {
    const ent = evt.target.closest("[data-entity-kind]");
    if (ent) {
      openEntityDrawer(ent.dataset.entityKind, ent.dataset.entityId, ent);
      return;
    }
    const runBtn = evt.target.closest("[data-drawer-run]");
    if (runBtn) {
      try {
        const payload = JSON.parse(runBtn.dataset.drawerRun);
        closeDrawer();
        runAnalysis({ payload, userDisplayText: describeToolPayload(payload) });
      } catch { /* noop */ }
    }
  });
}

bindEvents();
loadSystemStatus();
