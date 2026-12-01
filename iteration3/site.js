"use strict";
const $ = id => document.getElementById(id);
const format = value => typeof value === "number" ? value.toLocaleString("zh-CN", {maximumFractionDigits: 6}) : String(value ?? "—");
const text = value => String(value ?? "").replace(/[&<>"']/g, ch =>
  ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"})[ch]);
const titles = {content:"基于内容推荐", item_item:"Item-Item 协同过滤", kmeans:"K-Means",
  agglomerative:"凝聚式层次聚类", pagerank:"PageRank", random_walk:"随机游走"};
const algorithms = {recommend:["content","item_item"], community:["kmeans","agglomerative"], link:["pagerank","random_walk"]};
const labels = {READY:"校验通过", SUCCESS:"已完成", PARTIAL:"部分完成", BUILDING:"正在构建",
  GRAPH_NOT_READY:"图谱未构建", GRAPH_VALIDATION_FAILED:"图谱校验失败", VERSION_MISMATCH:"版本不一致",
  DATA_UNAVAILABLE:"数据不可用", MODEL_UNAVAILABLE:"模型不可用", INVALID_PARAMETER:"参数有误",
  NOT_COMPLETED:"尚未完成", UNKNOWN_ID:"未知 ID", INSUFFICIENT_HISTORY:"历史不足",
  NO_CANDIDATES:"候选不足", NO_CONNECTIONS:"缺少连接"};
const genreLabels = {Action:"动作",Adventure:"冒险",Animation:"动画","Children's":"儿童",Comedy:"喜剧",
  Crime:"犯罪",Documentary:"纪录",Drama:"剧情",Fantasy:"奇幻","Film-Noir":"黑色电影",Horror:"恐怖",
  Musical:"音乐剧",Mystery:"悬疑",Romance:"爱情","Sci-Fi":"科幻",Thriller:"惊悚",War:"战争",Western:"西部"};
const metricTitles = {count:"返回数", exclude_genres:"排除类型", neighbors:"邻居数", communities:"社区数",
  damping:"阻尼系数", iterations:"迭代次数", steps:"游走步数", modularity:"模块度", community_count:"社区数",
  elapsed_seconds:"耗时（秒）", embedding_dimensions:"节点表示维数", embedding_bytes:"表示字节数",
  held_out_pair_count:"评价期电影对", held_out_same_community:"同社区比例", same_community_by_size:"规模随机基线",
  held_out_agreement_above_baseline:"超出基线比例", recall_at_k:"Recall@K", ndcg_at_k:"NDCG@K",
  coverage:"覆盖率", evaluated_users:"评价用户数", held_out_colike_recall_at_k:"共同高分召回率",
  probe_movies:"评价电影数", probability_mass:"概率总和", ranked_nodes:"可排序节点", matrix_bytes:"矩阵字节数"};
let task = "recommend";
let latestRun = null;
let graph = null;
let busy = false;

async function read(url, options) {
  const response = await fetch(url, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.reason || (typeof data.detail === "string" ? data.detail :
    (data.detail || []).map(field => field.msg).join("、")) || "请求执行失败");
  return data;
}
function post(url, data) {
  return read(url, {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(data)});
}
function setTask(name) {
  task = name;
  latestRun = null;
  $("results").innerHTML = "";
  $("followup").hidden = true;
  $("result-state").textContent = "";
  $("query-id").value = "";
  $("query-id").placeholder = name === "recommend" ? "344" : "可选";
  $("question").placeholder = {recommend:"例如，为 UserID 344 推荐 10 部电影，排除恐怖片",
    community:"例如，电影 1 所在的电影社区有哪些代表电影？", link:"例如，比较 MovieID 1 的前 10 部关联电影"}[name];
  $("count-field").hidden = name === "community";
  $("link-kind-field").hidden = name !== "link";
  $("excluded-field").hidden = name !== "recommend";
  $("groups-field").hidden = name !== "community";
  $("community-id-field").hidden = name !== "community";
  $("algorithm").innerHTML = '<option value="">对照两种算法</option>' +
    algorithms[name].map(value => '<option value="' + value + '">' + titles[value] + '</option>').join("");
  document.querySelectorAll("[data-task]").forEach(button => button.setAttribute("aria-pressed", button.dataset.task === name));
  updateTarget();
}
function updateTarget() {
  const genre = task === "link" && $("link-kind").value === "genre";
  $("theme-field").hidden = !genre;
  $("query-id").hidden = genre;
  $("query-id").closest("label").hidden = genre;
  $("id-help").textContent = task === "recommend" ? "UserID" : task === "community" ? "MovieID，可选" : "可选";
}
async function refresh() {
  try {
    graph = await read("/api/graph/status");
    const ready = graph.status === "READY";
    const status = $("state");
    status.textContent = labels[graph.status] || graph.status;
    status.className = "pill " + (ready ? "ready" : "error");
    $("submit").disabled = !ready || busy;
    $("inspect-submit").disabled = !ready;
    $("graph-error").hidden = ready;
    $("graph-error").textContent = graph.reason || "";
    $("graph-version").textContent = graph.graph_version || "—";
    $("training-cutoff").textContent = graph.split ? graph.split.t1.slice(0, 10) + " UTC" : "—";
    $("evaluation").hidden = !graph.evaluation_ready;
    $("agent-status").textContent = graph.agent_configured ? "可按提示提取参数" : "使用上方参数直接查询";
    $("graph-metadata").textContent = JSON.stringify(graph, null, 2);
    for (const [name, value] of Object.entries({users:graph.entities?.users, movies:graph.entities?.movies,
      ratings:graph.relations?.RATED, edges:graph.relations?.MOVIE_SIMILARITY})) {
      $("total-" + name).textContent = format(value);
    }
  } catch (error) {
    $("state").textContent = "服务未响应";
    $("graph-error").textContent = error.message;
    $("graph-error").hidden = false;
  }
}
function options(data) {
  return Object.entries(data || {}).filter(([,value]) => value !== undefined && value !== null).map(([key,value]) =>
    text(metricTitles[key] || key) + " " + text(Array.isArray(value) ? value.join("、") || "无" : format(value))).join(" · ");
}
function movieTable(movies, recommendation) {
  if (!movies.length) return "<p>当前范围没有可排序的电影。</p>";
  return '<table><thead><tr><th>序</th><th>电影</th><th>分数</th></tr></thead><tbody>' + movies.map((movie, index) =>
    "<tr><td>" + (index + 1) + "</td><td><b>" + text(movie.title) + "</b> <small>#" + movie.movie_id + "</small>" +
    (recommendation ? "<details><summary>图谱证据</summary><ul>" + movie.evidence.map(entry => {
      const witnesses = entry.co_rating_witnesses ? " · 共同高分用户 " +
        entry.co_rating_witnesses.map(witness => "#" + witness.user_id + "（" + witness.history_movie_rating +
          " / " + witness.candidate_movie_rating + " 分）").join("、") : "";
      return "<li>用户 " + entry.user_id + " 给 " + text(entry.history_movie.title) + " " +
        entry.rating + " 分" + (entry.shared_genres.length ? " · 共享类型 " + text(entry.shared_genres.join("、")) : "") +
        text(witnesses) + " <small>" + text(entry.rated_relation.source) + " · " +
        text(entry.rated_relation.training_cutoff.slice(0,10)) + "</small></li>";
    }).join("") + "</ul></details>" : "") + "</td><td>" + format(movie.score) + "</td></tr>").join("") + "</tbody></table>";
}
function communityTable(result) {
  return '<table><thead><tr><th>社区</th><th>代表电影</th><th>成员 · 边数</th></tr></thead><tbody>' +
    result.communities.map(group => "<tr><td>" + group.community_id + "</td><td>" +
      group.representatives.map(movie => text(movie.title)).join("、") + "</td><td>" +
      format(group.movie_count) + " · " + format(group.internal_edges) + "</td></tr>").join("") +
    '</tbody></table><h3 style="margin-top:1rem">社区 ' + result.selected_community + ' 的代表性子图</h3>' +
    '<canvas class="canvas" aria-label="社区代表性电影子图" role="img"></canvas><details><summary>节点与边权重</summary><ul>' +
    result.subgraph.edges.map(edge => "<li>#" + edge.source + " 与 #" + edge.target + " · " + format(edge.weight) + "</li>").join("") +
    "</ul></details>";
}
function draw(canvas, graphData) {
  const ratio = window.devicePixelRatio || 1;
  const width = canvas.clientWidth, height = canvas.clientHeight;
  if (!width || !height) return;
  canvas.width = width * ratio;
  canvas.height = height * ratio;
  const context = canvas.getContext("2d");
  context.scale(ratio, ratio);
  const r = Math.min(width, height) * .33;
  const points = new Map(graphData.nodes.map((node, i) => {
    const theta = (i / graphData.nodes.length) * Math.PI * 2 - Math.PI / 2;
    return [node.movie_id, [width / 2 + r * Math.cos(theta), height / 2 + r * Math.sin(theta)]];
  }));
  graphData.edges.forEach(edge => {
    const source = points.get(edge.source), target = points.get(edge.target);
    context.beginPath(); context.moveTo(...source); context.lineTo(...target);
    context.strokeStyle = "rgba(45,80,155," + Math.min(.7, .18 + edge.weight) + ")";
    context.lineWidth = 1 + 2 * edge.weight; context.stroke();
  });
  points.forEach(([x,y], id) => {
    context.beginPath(); context.arc(x, y, 6, 0, Math.PI * 2); context.fillStyle = "#345699"; context.fill();
    context.font = "11px sans-serif"; context.textAlign = "center"; context.fillText("#" + id, x, y + 20);
  });
}
function render(record) {
  latestRun = record.run_id;
  $("result-state").textContent = labels[record.status] || record.status;
  const resultHtml = record.results.map(result => {
    if (result.status !== "SUCCESS") return '<article class="card"><h3>' + text(titles[result.algorithm]) +
      '</h3><p class="notice">' + text(result.reason) + "</p></article>";
    const summary = [options(result.parameters), options(result.metrics), result.elapsed_seconds === undefined ? "" :
      "耗时 " + format(result.elapsed_seconds) + " 秒"].filter(Boolean).join(" · ");
    return '<article class="card"><h3>' + text(titles[result.algorithm]) + '</h3><p class="metrics">' + summary +
      '</p>' + (result.score_explanation ? '<p class="metrics">' + text(result.score_explanation) + '</p>' : "") +
      (result.candidate_shortfall ? '<p class="metrics">可返回的候选少于请求数量。</p>' : "") +
      (result.movies ? movieTable(result.movies, record.task === "recommend") : communityTable(result)) +
      (result.evaluation ? '<details><summary>离线评价</summary><p class="metrics">' +
        options(result.evaluation) + "</p></details>" : "<p class=\"metrics\">离线评价尚未生成</p>") + "</article>";
  }).join("");
  $("results").innerHTML = '<div class="action-line"><a href="/api/graph/runs/' + record.run_id +
    '/download">下载本次结果</a><code>' + text(record.graph_version) + "</code>" +
    (record.comparison ? "<span>两种排序重合 " + record.comparison.top_k_overlap + " 部电影</span>" : "") +
    "</div>" + resultHtml;
  const canvases = [...$("results").querySelectorAll("canvas")];
  record.results.filter(result => result.subgraph).forEach((result,i) => {
    draw(canvases[i], result.subgraph);
    new ResizeObserver(() => draw(canvases[i], result.subgraph)).observe(canvases[i]);
  });
  $("followup").hidden = !graph.agent_configured || !["SUCCESS", "PARTIAL"].includes(record.status);
  $("followup-response").textContent = "";
}
$("query").addEventListener("submit", async event => {
  event.preventDefault();
  if (busy || graph?.status !== "READY") return;
  const request = {task};
  const question = $("question").value.trim();
  const id = $("query-id").value;
  if ($("algorithm").value) request.algorithm = $("algorithm").value;
  if (question) request.question = question;
  if (!question && task !== "community") request.count = Number($("count").value || 10);
  if (task === "recommend") {
    if (id) request.user_id = Number(id);
    if ($("excluded").value) request.exclude_genres = [$("excluded").value];
  }
  if (task === "community") {
    if (id) request.movie_id = Number(id);
    if ($("groups").value) request.communities = Number($("groups").value);
    if ($("community-id").value) request.community_id = Number($("community-id").value);
  }
  if (task === "link") {
    const kind = $("link-kind").value;
    if (kind === "genre" && $("theme").value) request.genre = $("theme").value;
    if (kind !== "genre" && id) request[kind] = Number(id);
  }
  busy = true; $("submit").disabled = true;
  document.querySelectorAll("[data-task]").forEach(button => button.disabled = true);
  $("result-state").textContent = "正在执行";
  try {
    render(await post("/api/graph/runs", request));
  } catch (error) {
    $("results").innerHTML = '<p class="notice">' + text(error.message) + "</p>";
    $("result-state").textContent = "执行失败";
    $("followup").hidden = true;
  } finally {
    busy = false; $("submit").disabled = graph.status !== "READY";
    document.querySelectorAll("[data-task]").forEach(button => button.disabled = false);
  }
});
$("followup").addEventListener("submit", async event => {
  event.preventDefault();
  const result = $("followup-response");
  result.textContent = "正在读取本次结果";
  try { result.textContent = (await post("/api/graph/runs/" + latestRun + "/ask",
    {question:$("followup-text").value})).answer; }
  catch (error) { result.textContent = error.message; }
});
$("inspect").addEventListener("submit", async event => {
  event.preventDefault();
  const outlet = $("node-result");
  try {
    const kind = $("node-kind").value, id = $("node-id").value.trim();
    const item = await read("/api/graph/nodes/" + kind + "/" + encodeURIComponent(id));
    const links = item.related || item.movies || item.ratings || [];
    const list = links.map(relation => {
      const movie = relation.movie || relation;
      return "<li>" + text(movie.title) + " <small>#" + movie.movie_id +
        (relation.rating === undefined ? "" : " · " + relation.rating + " 分") +
        (relation.weight === undefined ? "" : " · " + format(relation.weight)) + "</small></li>";
    }).join("");
    outlet.innerHTML = "<h3>" + text(item.title || item.genre || "用户 " + item.user_id) +
      "</h3><p class=\"metrics\">" + text(item.provenance.source) + " · " +
      text(item.provenance.training_cutoff.slice(0,10)) + "</p><ul>" + list +
      "</ul><details><summary>查看属性和来源</summary><pre class=\"metadata\">" + text(JSON.stringify(item,null,2)) + "</pre></details>";
  } catch (error) { outlet.innerHTML = '<p class="notice">' + text(error.message) + "</p>"; }
});
document.querySelectorAll("[data-task]").forEach(button => button.addEventListener("click", () => setTask(button.dataset.task)));
$("link-kind").addEventListener("change", updateTarget);
$("graph-detail").addEventListener("click", () => {
  $("graph-metadata").hidden = !$("graph-metadata").hidden;
});
for (const id of ["excluded","theme"]) {
  $(id).innerHTML = '<option value="">' + (id === "excluded" ? "无" : "全部") + "</option>" +
    Object.entries(genreLabels).map(([key,label]) => '<option value="' + text(key) + '">' + text(label) + "</option>").join("");
}
setTask("recommend");
refresh();
