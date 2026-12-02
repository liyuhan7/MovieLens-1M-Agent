export const STATE_LABELS = {
  READY: "就绪",
  SUCCESS: "已完成",
  PARTIAL: "部分完成",
  DEGRADED: "部分异常",
  GRAPH_NOT_READY: "图谱未构建",
  GRAPH_VALIDATION_FAILED: "图谱校验失败",
  VERSION_MISMATCH: "版本不一致",
  DATA_UNAVAILABLE: "数据不可用",
  MODEL_UNAVAILABLE: "模型不可用",
  INVALID_PARAMETER: "参数有误",
  NOT_COMPLETED: "尚未完成",
  UNKNOWN_ID: "未知编号",
  UNKNOWN_USER: "未知用户",
  UNKNOWN_MOVIE: "未知电影",
  INSUFFICIENT_HISTORY: "历史不足",
  NO_CANDIDATES: "候选不足",
  NO_CONNECTIONS: "缺少连接",
};

export const ALG_LABELS = {
  hadoop_clean: "Hadoop MapReduce 清洗评分",
  logistic_regression: "逻辑回归",
  decision_tree: "决策树",
  kmeans: "K-Means",
  dbscan: "DBSCAN",
  pca: "PCA",
  truncated_svd: "Truncated SVD",
  content: "基于内容推荐",
  item_item: "Item-Item 协同过滤",
  agglomerative: "凝聚式层次聚类",
  pagerank: "PageRank",
  random_walk: "随机游走",
};

export const TASK_ALGS = {
  cleaning: ["hadoop_clean"],
  classification: ["logistic_regression", "decision_tree"],
  clustering: ["kmeans", "dbscan"],
  reduction: ["pca", "truncated_svd"],
  recommend: ["content", "item_item"],
  community: ["kmeans", "agglomerative"],
  link: ["pagerank", "random_walk"],
};

export const DIM_LABELS = {
  accurate: "准确性",
  complete: "完整性",
  unique: "唯一性",
  up_to_date: "时效性",
  consistent: "一致性",
};

export const ACTION_LABELS = {
  keep: "正常保留",
  repair: "规则修复",
  dedup: "重复去重",
  isolate: "异常隔离",
  log: "登记留存",
};

export const METRIC_LABELS = {
  accuracy: "准确率",
  f1: "F1",
  roc_auc: "ROC-AUC",
  log_loss: "Log Loss",
  silhouette: "轮廓系数",
  cluster_count: "群体数",
  noise_ratio: "噪声比例",
  explained_variance: "解释方差比例",
  reconstruction_rmse: "重构 RMSE",
  ari: "ARI",
  nmi: "NMI",
  recall_at_k: "Recall@10",
  ndcg_at_k: "NDCG@10",
  coverage: "覆盖率",
  evaluated_users: "评价用户数",
  modularity: "模块度",
  community_count: "社区数",
  held_out_same_community: "留出同社区比例",
  same_community_by_size: "规模随机基线",
  held_out_agreement_above_baseline: "超出基线比例",
  held_out_colike_recall_at_k: "共同高分召回率",
  probe_movies: "探针电影数",
  probability_mass: "概率总和",
  ranked_nodes: "可排序节点数",
  elapsed_seconds: "耗时（秒）",
  fit_seconds: "拟合耗时（秒）",
  matrix_bytes: "转移矩阵大小",
  embedding_bytes: "节点表示大小",
  model_bytes: "模型大小",
  coordinate_bytes: "坐标大小",
  neighbors: "邻居数",
  communities: "社区数",
  damping: "阻尼系数",
  iterations: "迭代次数",
  steps: "游走步数",
  count: "返回数量",
  exclude_genres: "排除类型",
};

/* Colorblind-safe scientific categorical palette */
export const SCI_PALETTE = [
  "#1b4d7a",
  "#0e8a7c",
  "#c97b19",
  "#b83b5e",
  "#6b4c9a",
  "#4d7c0f",
  "#0284c7",
  "#9a5b08",
  "#3b82f6",
  "#14b8a6",
];

export const CAPABILITY_GROUPS = [
  {
    group: "数据治理",
    items: [
      { task: "cleaning", label: "数据清洗与五维评分", requires: "cleaning", payload: { task: "cleaning", table: "all" } },
    ],
  },
  {
    group: "用户分析模型",
    items: [
      { task: "classification", label: "高分评分预测", requires: "analytics", payload: { task: "classification", user_id: 344, movie_id: 1 } },
      { task: "clustering", label: "用户偏好分群", requires: "analytics", payload: { task: "clustering", user_ids: [344] } },
      { task: "reduction", label: "画像降维对照", requires: "analytics", payload: { task: "reduction", dimensions: 2 } },
    ],
  },
  {
    group: "电影知识图谱",
    items: [
      { task: "recommend", label: "图谱个性化推荐", requires: "graph", payload: { task: "recommend", user_id: 344, count: 10, exclude_genres: ["Horror"] } },
      { task: "community", label: "电影社区发现", requires: "graph", payload: { task: "community", movie_id: 1 } },
      { task: "link", label: "图谱链接分析", requires: "graph", payload: { task: "link", movie_id: 1, count: 10 } },
    ],
  },
];

export const STARTERS = [
  {
    label: "数据清洗与质量评估",
    prompt: "核验三表清洗质量与异常处置分布",
    payload: { task: "cleaning", table: "all" },
    requires: "cleaning",
  },
  {
    label: "高分评分预测",
    prompt: "预测用户 344 对电影 1 给出高分的概率",
    payload: { task: "classification", user_id: 344, movie_id: 1 },
    requires: "analytics",
  },
  {
    label: "用户偏好分群",
    prompt: "定位用户 344 所在观影群体并对比双聚类算法",
    payload: { task: "clustering", user_ids: [344] },
    requires: "analytics",
  },
  {
    label: "用户画像降维",
    prompt: "对比 PCA 与 Truncated SVD 二维投影与聚类保真度",
    payload: { task: "reduction", dimensions: 2 },
    requires: "analytics",
  },
  {
    label: "电影个性化推荐",
    prompt: "为用户 344 推荐 10 部非恐怖电影并绘制推理图谱",
    payload: { task: "recommend", user_id: 344, count: 10, exclude_genres: ["Horror"] },
    requires: "graph",
  },
  {
    label: "电影社区发现",
    prompt: "探索电影 1 所属社区并渲染代表性子图",
    payload: { task: "community", movie_id: 1 },
    requires: "graph",
  },
  {
    label: "电影链接分析",
    prompt: "以电影 1 为种子运行 PageRank 与随机游走拓扑分析",
    payload: { task: "link", movie_id: 1, count: 10 },
    requires: "graph",
  },
];

export function esc(val) {
  return String(val ?? "").replace(/[&<>"']/g, (ch) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]
  ));
}

export function fmt(val, digits = 4) {
  if (val === null || val === undefined || val === "") return "-";
  if (typeof val === "number") {
    if (!Number.isFinite(val)) return "-";
    if (Number.isInteger(val)) return val.toLocaleString("zh-CN");
    return val.toLocaleString("zh-CN", { maximumFractionDigits: digits });
  }
  return String(val);
}

export function fmtBytes(bytes) {
  if (typeof bytes !== "number") return "-";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function fmtRelativeTime(ts) {
  if (!ts) return "";
  const diff = Math.max(0, Date.now() - ts);
  const mins = Math.floor(diff / 60000);
  if (mins < 1) return "刚刚";
  if (mins < 60) return `${mins} 分钟前`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs} 小时前`;
  const days = Math.floor(hrs / 24);
  if (days < 7) return `${days} 天前`;
  const d = new Date(ts);
  return `${d.getMonth() + 1}/${d.getDate()}`;
}

export function statusTone(code) {
  if (code === "READY" || code === "SUCCESS") return "ok";
  if (code === "PARTIAL" || code === "DEGRADED") return "warn";
  return "bad";
}

export function clusterColor(gid) {
  if (gid === -1) return "#64748b";
  return SCI_PALETTE[Math.abs(gid) % SCI_PALETTE.length];
}

export function entityBtn(kind, id, label) {
  return `<button type="button" class="entity-link" data-entity-kind="${esc(kind)}" data-entity-id="${esc(id)}">${esc(label)}</button>`;
}

export async function apiJson(url, options) {
  const res = await fetch(url, options);
  let data = {};
  try {
    data = await res.json();
  } catch {
    data = {};
  }
  if (!res.ok) {
    const err = new Error(
      data.reason ||
      (typeof data.detail === "string" ? data.detail : (data.detail || []).map((x) => x.msg).join("、")) ||
      `请求失败（HTTP ${res.status}）`
    );
    err.statusCode = res.status;
    err.apiStatus = data.status || "FAILED";
    throw err;
  }
  return data;
}
