import { ACTION_LABELS, ALG_LABELS, esc, fmt } from "./constants.js";

/* On-demand hover explanations for scientific metrics & key hyperparameters */
export const METRIC_TIPS = {
  roc_auc: "ROC-AUC 衡量模型区分高分与低分样本的排序能力（0.5 为随机猜测，越接近 1 越强，通常 >0.75 说明区分度良好）。",
  f1: "F1 是高分预测精确率与召回率的调和平均（0 到 1，越高代表正类识别越均衡）。",
  accuracy: "测试集上预测类别与真实是否 ≥4 分一致的样本占比。",
  log_loss: "对数损失衡量预测概率与真实标签之间的校准误差，数值越低说明输出概率越可信。",
  silhouette: "轮廓系数取值 [-1, 1]，衡量样本与同簇紧密度相比于邻近簇的分离度。连续过渡型口味数据在全覆盖聚类下往往偏低。",
  noise_ratio: "DBSCAN 将局部密度不足以成簇的边缘样本标为噪声（-1），该比例反映未被归入核心簇的用户占比。",
  explained_variance: "保留的少数主方向所能解释的原始 21 维总方差比例，越高说明信息压缩损失越小。",
  reconstruction_rmse: "将降维后坐标反变换回 21 维空间后与原始画像的均方根误差，数值越低保真度越高。",
  ari: "调整兰德指数（ARI，最高为 1，0 接近随机）衡量降维后重新聚类与原 21 维聚类结果的一致性。",
  nmi: "标准化互信息（NMI，范围 0 到 1）从信息论角度度量降维前后簇划分的共享信息量。",
  ndcg_at_k: "NDCG@10 衡量前 10 位推荐列表中命中测试期高分电影的数量及排序位置，越靠前得分越高。",
  recall_at_k: "Recall@10 表示用户测试期真实高分电影中，被前 10 位推荐列表召回的比例。",
  coverage: "离线评测中所有推荐列表共同覆盖到的去重电影占全库比例，反映推荐多样性。",
  modularity: "模块度 Q（范围 -0.5 到 1）衡量社区内部连边密度超出随机图期望的程度，通常 Q > 0.3 即表明社区内紧外疏结构显著。",
  held_out_agreement_above_baseline: "测试期被同一用户共同打高分的电影对，落在同一社区的比例超出按社区规模随机抽样基线的净增益。",
  probability_mass: "全图所有 3,645 部电影的访问概率总和，理论上严格守恒为 1.0。",
  held_out_colike_recall_at_k: "测试期与探针电影被同一用户共同打高分的影片中，进入链接分析前 10 位的召回比例。",
};

/* Natural mechanism narratives for the Algorithm Comparison tab */
export const ALGORITHM_GUIDES = {
  hadoop_clean: {
    summary: "单次完整管线串联 12 次 Hadoop MapReduce 作业（2 次参照主键提取、6 次清洗前后五维评分、4 次规则清洗），按严格规则区分「修复、去重、隔离、登记」，并核验 R7 重复评分去重未跨过训练截止时间 T1。",
    paramNote: "支持按评分表、用户表、电影表分别核查规则命中与清洗前后五维得分提升。",
    tradeoff: "修复保留原记录并纠正格式（如毫秒时间戳转秒、电影类型规整），隔离则剔除悬空外键或越界脏数据，统计口径彼此独立。",
  },
  logistic_regression: {
    summary: "对标准化后的 26 维事件特征（用户人口属性、电影年份与 18 类标签、冻结至 T1 的用户/电影历史评分数与均分）做线性加权并通过 Sigmoid 输出高分概率。",
    paramNote: "正则化系数 C 控制惩罚强度（当前选定 C=0.1，较小的值可抑制特征共线性导致的过拟合），参数由验证期 ROC-AUC 选定。",
    tradeoff: "训练极快（不足 1 秒）、概率平滑可解释，但难以直接捕捉特征间的非线性组合。",
  },
  decision_tree: {
    summary: "在同一 26 维标准化特征上递归寻找信息增益最优的切分阈值，通过树状规则组合判定高分概率。",
    paramNote: "最大深度 max_depth（当前 10）与叶节点最小样本数 min_samples_leaf（当前 200）共同约束树复杂度，防止对局部样本过拟合。",
    tradeoff: "能捕捉用户历史均分与影片口碑之间的非线性交互，测试 ROC-AUC 与 F1 略高于逻辑回归，但拟合耗时明显更长。",
  },
  kmeans: {
    summary: "在 6,002 位合格用户（训练期评分 ≥20 条）的 21 维标准化偏好画像（18 类电影评分均值 + 对数评分数 + 均分 + 标准差）上，按欧氏距离将全部用户划分到 k 个球状质心簇。",
    paramNote: "聚类数 k 决定细分粒度（默认由验证期评分预测误差选定 k=8）；增大 k 会拆出更细小群体，减小 k 则合并为更粗泛的大类。",
    tradeoff: "能覆盖 100% 合格用户、分群稳定，但在连续过渡的观影口味空间里簇边界交叠较多，整体轮廓系数相对偏低。",
  },
  dbscan: {
    summary: "在同一 21 维用户画像空间按局部密度连接核心点形成任意形状的群体，将稀疏过渡区的跨界用户标记为离群噪声（-1）。",
    paramNote: "邻域半径 eps（默认 2.5）与核心点最小邻居数 min_samples（默认 12）控制成簇门槛；eps 越小越严格、噪声比例越高。",
    tradeoff: "不强行归类跨界用户，保留下来的核心群体内部一致性显著更高（轮廓系数更高），但约四成用户会被归为离群点。",
  },
  pca: {
    summary: "先对 21 维用户画像做列均值中心化，再求协方差矩阵的最大方差正交主轴，将数据投影到低维子空间并重新聚类对照。",
    paramNote: "目标维数 d（默认 2 维）决定保留的主成分个数；维数越高解释方差越高、重构 RMSE 越低，但高于 2 维时二维视图仅展示前两个主方向。",
    tradeoff: "因中心化去除了均值偏移，在同等维数下通常比 Truncated SVD 保留更高的解释方差，且与原 21 维聚类的一致性（ARI/NMI）更优。",
  },
  truncated_svd: {
    summary: "不对特征矩阵做均值中心化，直接执行截断奇异值分解提取前 d 个奇异向量，适合保留稀疏结构的大规模矩阵压缩。",
    paramNote: "目标维数 d 与对照聚类参数同 PCA 对齐，以便在相同条件下比较保真度、聚类一致性与内存开销。",
    tradeoff: "无需中心化、天然适配稀疏矩阵，但在稠密非零均值的用户画像上，首个奇异方向会吸收部分均值偏移，解释方差略低于 PCA。",
  },
  content: {
    summary: "聚合目标用户在训练期给出 ≥4 分电影的类型权重，经 L2 归一化构造用户类型偏好向量，再与候选电影类型向量计算余弦相似度排序。",
    paramNote: "受返回数量 count 与排除类型 exclude_genres 约束，已自动过滤用户训练期看过的电影。",
    tradeoff: "计算轻量且冷启动友好，但仅依赖 18 维粗粒度类型标签，易出现多部同类型影片并列同分，离线 NDCG@10 明显低于协同过滤。",
  },
  item_item: {
    summary: "沿训练期共同高分构建的电影相似网络（保留每部电影 Top-neighbors 邻居），按用户历史高分电影的评分权重累加候选电影的协同相似度得分。",
    paramNote: "邻居截断数 neighbors（默认 40）控制每部历史片扩散的相似邻居范围；过大易引入长尾噪声，过小会损失召回。",
    tradeoff: "充分利用全网用户的共同高分模式，每条推荐均附带可核验的共同高分见证用户，测试期 NDCG@10 约为内容推荐的 10 倍。",
  },
  kmeans_community: {
    summary: "先对 3,645 部电影的归一化相似投影矩阵（57,319 条边）做 24 维 Truncated SVD 谱嵌入并归一化，再用 K-Means 切分为指定数量的电影社区。",
    paramNote: "社区数 communities（默认由验证期选定 6，可调 2 到 30）决定网络划分粒度。",
    tradeoff: "计算迅速且图内聚模块度 Q 更高（0.649），各社区规模相对均衡。",
  },
  agglomerative: {
    summary: "在同一 24 维电影投影节点嵌入上，采用 Ward 最小方差准则自底向上逐层合并相似节点，形成层次化社区划分。",
    paramNote: "社区数 communities 指定最终在层次树上的截断层数，便于与 K-Means 在同粒度下直接对比。",
    tradeoff: "无需随机初始化、层次结构确定可复现，留出期同社区绝对命中率略高，但耗时略高于 K-Means 且模块度稍低。",
  },
  pagerank: {
    summary: "在行归一化的电影投影转移概率矩阵上执行带重启概率的幂迭代 p = d·Tp + (1-d)·s，直至收敛至全局稳态访问概率（全图和为 1）。",
    paramNote: "阻尼系数 d（默认 0.95）控制沿图边继续跳转的概率：d 越大越倾向远跳扩散到全图枢纽节点，d 越小越贴近起始种子。",
    tradeoff: "能捕捉多跳全局结构中心性，适合发现跨局部圈层的关键枢纽影片，但容易受全网高连接度经典片主导。",
  },
  random_walk: {
    summary: "从起始种子分布出发在电影投影转移矩阵上精确推进有限步，统计各节点在前 steps 步内的平均访问概率（全图和为 1）。",
    paramNote: "游走步数 steps（默认 2）控制局部探索半径：步数越少越聚焦直接 1 到 2 跳强相关近邻，步数增多会逐步趋近稳态。",
    tradeoff: "计算极快且强保留种子局部语义（如续集与同源题材影片），在测试期共同高分召回率上略优于稳态 PageRank。",
  },
};

export function metricTip(key, label) {
  const tip = METRIC_TIPS[key];
  if (!tip) return esc(label);
  return `<span class="metric-with-tip">${esc(label)}<span class="info-tip-wrap"><button type="button" class="inline-tip-btn" aria-label="${esc(label)}说明">?</button><span class="info-tooltip" role="tooltip">${esc(tip)}</span></span></span>`;
}

export function renderInsightStrip(html) {
  if (!html) return "";
  return `<div class="insight-note">${html}</div>`;
}

/* ---------- Dynamic Per-Task Narrative Builders ---------- */

export function buildCleaningInsight(tableKey, scores, disp, rowChange) {
  const tableName = { ratings: "评分表", users: "用户表", movies: "电影表" }[tableKey] || "数据表";
  const gain = (scores.composite_clean - scores.composite_raw).toFixed(2);
  const topNonKeep = (disp.by_rule || []).filter((r) => r.action !== "keep").slice(0, 2);
  const topText = topNonKeep.length
    ? `主要处置集中在 ${topNonKeep.map((r) => `<strong>${esc(r.rule)}</strong>（${esc(r.label)}，${fmt(r.count)} 条）`).join(" 与 ")}`
    : "该表记录整体规范，未触发大规模异常处置";
  const staticNote = tableKey !== "ratings" ? "；由于该表为静态档案表不含事件时间戳，不适用时效性维度" : "";
  return `${tableName}综合质量分由 <strong>${fmt(scores.composite_raw, 2)}</strong> 提升至 <strong>${fmt(scores.composite_clean, 2)}</strong>（+${gain}），共移除或隔离 ${fmt(rowChange.removed)} 条不可靠记录。${topText}。修复动作保留并规范化原记录，隔离动作剔除异常行，二者分列核算${staticNote}。`;
}

export function buildClassificationInsight(block) {
  const valid = (block.results || []).filter((x) => x.status === "SUCCESS");
  if (!valid.length) return "";
  const lr = valid.find((x) => x.algorithm === "logistic_regression");
  const dt = valid.find((x) => x.algorithm === "decision_tree");
  const first = valid[0];
  const ctx = first.feature_context;

  const ctxParts = [];
  if (ctx) {
    if (ctx.user_rating_count > 0) {
      ctxParts.push(`用户 #${first.user_id} 训练期共评分 ${fmt(ctx.user_rating_count)} 次、均分 ${fmt(ctx.user_mean_rating, 2)}`);
    } else {
      ctxParts.push(`用户 #${first.user_id} 在训练期尚无历史评分`);
    }
    if (ctx.movie_rating_count > 0) {
      ctxParts.push(`该电影训练期被评 ${fmt(ctx.movie_rating_count)} 次、均分 ${fmt(ctx.movie_mean_rating, 2)}`);
    }
  }
  const ctxLine = ctxParts.length ? `模型基于 26 维事件特征进行推理（${ctxParts.join("，")}）。` : "模型基于 26 维用户、电影及冻结至 T1 的历史统计特征进行推理。";

  if (lr && dt) {
    const pLr = (lr.result.positive_probability * 100).toFixed(1);
    const pDt = (dt.result.positive_probability * 100).toFixed(1);
    const same = lr.result.predicted_class === dt.result.predicted_class;
    const verdict = lr.result.predicted_class === 1 ? "高分（≥4 分）" : "低分（<4 分）";
    const cmpLine = same
      ? `逻辑回归（${pLr}%）与决策树（${pDt}%）在 50% 阈值下均判为<strong>${verdict}</strong>，线性加权与非线性切分结论一致。`
      : `两模型结论存在分歧：逻辑回归给出 ${pLr}%，决策树给出 ${pDt}%，表明该样本在非线性特征交互上存在边界差异。`;
    return `${ctxLine}${cmpLine}该概率以「用户实际发生评分」为前提条件。`;
  }
  const p = (first.result.positive_probability * 100).toFixed(1);
  const verdict = first.result.predicted_class === 1 ? "高分（≥4 分）" : "低分（<4 分）";
  return `${ctxLine}${ALG_LABELS[first.algorithm]}给出高分概率 <strong>${p}%</strong>，判为<strong>${verdict}</strong>（以已发生评分为前提）。`;
}

export function buildClusteringInsight(block) {
  const km = (block.results || []).find((x) => x.algorithm === "kmeans" && x.status === "SUCCESS");
  const db = (block.results || []).find((x) => x.algorithm === "dbscan" && x.status === "SUCCESS");
  const parts = ["左侧散点图将 6,002 位合格用户（训练期评分 ≥20 条）的 21 维观影偏好画像投影至二维平面，并以红点标出本次查询用户的位置。"];
  if (km && db && km.metrics && db.metrics) {
    parts.push(
      `观影口味在群体间呈连续过渡而非孤立团块：K-Means（k=${km.parameters?.n_clusters ?? km.metrics.cluster_count}）强制覆盖全员，因此轮廓系数为 <strong>${fmt(km.metrics.silhouette, 4)}</strong>；DBSCAN（eps=${db.parameters?.eps ?? "-"}）将 <strong>${fmt(db.metrics.noise_ratio * 100, 1)}%</strong> 的跨界用户标为离群噪声（-1），仅保留高密度核心群体，非噪声点轮廓系数因此升至 <strong>${fmt(db.metrics.silhouette, 4)}</strong>。`
    );
  } else if (km?.metrics) {
    parts.push(`K-Means 将合格用户划分为 ${km.metrics.cluster_count} 个偏好群体，整体轮廓系数为 ${fmt(km.metrics.silhouette, 4)}。`);
  } else if (db?.metrics) {
    parts.push(`DBSCAN 识别出 ${db.metrics.cluster_count} 个高密度核心群体（非噪声轮廓系数 ${fmt(db.metrics.silhouette, 4)}），并将 ${fmt(db.metrics.noise_ratio * 100, 1)}% 的边缘用户标为离群噪声。`);
  }
  return parts.join("");
}

export function buildReductionInsight(block) {
  const pca = (block.results || []).find((x) => x.algorithm === "pca" && x.status === "SUCCESS");
  const svd = (block.results || []).find((x) => x.algorithm === "truncated_svd" && x.status === "SUCCESS");
  const first = pca || svd;
  if (!first) return "";
  const dims = first.result.reduced_dimensions;
  const parts = [];
  if (pca && svd) {
    parts.push(
      `将 21 维用户画像压缩至 ${dims} 维后，先做均值中心化的 PCA 保留了 <strong>${fmt(pca.result.explained_variance * 100, 1)}%</strong> 的方差（重构 RMSE ${fmt(pca.result.reconstruction_rmse, 3)}），高于不中心化的 Truncated SVD（${fmt(svd.result.explained_variance * 100, 1)}%，RMSE ${fmt(svd.result.reconstruction_rmse, 3)}）。`
    );
  } else {
    parts.push(
      `${ALG_LABELS[first.algorithm]}将 21 维压缩至 ${dims} 维，保留了 <strong>${fmt(first.result.explained_variance * 100, 1)}%</strong> 的原始方差（重构 RMSE ${fmt(first.result.reconstruction_rmse, 3)}）。`
    );
  }
  const beforeSil = first.result.clustering_comparison?.before?.silhouette;
  const afterSil = first.result.clustering_comparison?.after?.silhouette;
  const ari = first.result.clustering_comparison?.ari;
  const nmi = first.result.clustering_comparison?.nmi;
  if (beforeSil !== undefined && afterSil !== undefined) {
    parts.push(
      `注意：压缩后轮廓系数由 ${fmt(beforeSil, 3)} 升至 ${fmt(afterSil, 3)} 是低维空间距离折叠导致的几何现象，并不意味着聚类更准确；衡量原高维分群结构是否保真的核心判据是 <strong>ARI (${fmt(ari, 3)})</strong> 与 <strong>NMI (${fmt(nmi, 3)})</strong>。`
    );
  }
  return parts.join("");
}

export function buildRecommendInsight(block) {
  const content = (block.results || []).find((x) => x.algorithm === "content" && x.status === "SUCCESS");
  const cf = (block.results || []).find((x) => x.algorithm === "item_item" && x.status === "SUCCESS");
  const overlap = block.comparison?.top_k_overlap;
  const parts = [];
  if (content && cf) {
    const nb = cf.parameters?.neighbors ?? 40;
    const ndcgC = content.evaluation?.ndcg_at_k;
    const ndcgI = cf.evaluation?.ndcg_at_k;
    const evalNote = (ndcgC !== undefined && ndcgI !== undefined)
      ? `（测试期 NDCG@10：协同过滤 ${fmt(ndcgI, 4)} vs 基于内容 ${fmt(ndcgC, 4)}）`
      : "";
    parts.push(
      `基于内容推荐通过「高分类型偏好 × 电影类型」余弦匹配排序，18 维类型粒度较粗因此容易出现并列同分；Item-Item 协同过滤沿电影相似网络聚合 Top-${nb} 邻居权重，引入了全网共同高分用户信号${evalNote}。`
    );
    if (overlap !== undefined) {
      parts.push(
        overlap === 0
          ? "两套算法侧重维度不同（纯类型匹配 vs 群体共现），因此本次前序榜单重合 0 部；上方图谱可切换查看各自可核验的多跳推理路径。"
          : `两种路线在本次榜单中重合 ${overlap} 部电影；点击上方图谱任意绿钻节点可沿边追溯历史高分依据。`
      );
    }
  } else {
    const only = content || cf;
    if (!only) return "";
    parts.push(
      only.algorithm === "content"
        ? "基于内容推荐聚合用户训练期 ≥4 分电影的类型偏好向量，按余弦相似度匹配未看影片，并在图谱中标出共享类型路径。"
        : `Item-Item 协同过滤沿共同高分相似图聚合前 ${only.parameters?.neighbors ?? 40} 个近邻电影权重，每条推荐均附带共同高分见证用户路径。`
    );
  }
  return parts.join("");
}

export function buildCommunityInsight(block) {
  const valid = (block.results || []).filter((x) => x.status === "SUCCESS");
  if (!valid.length) return "";
  const first = valid[0];
  const groups = first.metrics?.community_count ?? "-";
  const km = valid.find((x) => x.algorithm === "kmeans");
  const ag = valid.find((x) => x.algorithm === "agglomerative");
  const intro = `系统先将 3,645 部电影的 57,319 条相似投影边压缩为 24 维 Truncated SVD 节点向量，再切分为 <strong>${groups}</strong> 个电影社区。`;
  if (km && ag) {
    const qKm = km.metrics?.modularity;
    const qAg = ag.metrics?.modularity;
    return `${intro}模块度 Q 衡量社区「内紧外疏」程度（通常 >0.3 即说明结构显著）：本次 K-Means 模块度为 <strong>${fmt(qKm, 4)}</strong>，凝聚式层次聚类为 <strong>${fmt(qAg, 4)}</strong>，两者均呈现高内聚社区结构。图谱中连线越粗代表电影间投影相似度越高。`;
  }
  return `${intro}${ALG_LABELS[first.algorithm]}的图内聚模块度 Q 为 <strong>${fmt(first.metrics?.modularity, 4)}</strong>（>0.3 即为显著社区结构），图谱展示当前聚焦社区内最强关联的局部子图。`;
}

export function buildLinkInsight(block) {
  const pr = (block.results || []).find((x) => x.algorithm === "pagerank" && x.status === "SUCCESS");
  const rw = (block.results || []).find((x) => x.algorithm === "random_walk" && x.status === "SUCCESS");
  const parts = ["全图 3,645 部电影的访问概率总和严格守恒为 <strong>1.0</strong>，因此单个节点的概率数值通常在千分位至百分位量级。"];
  if (pr && rw) {
    const d = pr.parameters?.damping ?? 0.95;
    const st = rw.parameters?.steps ?? 2;
    parts.push(
      `PageRank（阻尼 d=${d}，迭代 ${pr.parameters?.iterations ?? "-"} 轮收敛）反映全图多跳稳态中心性，容易推高跨圈层的枢纽经典片；随机游走（steps=${st} 步）聚焦种子的局部直接邻域，排序更贴近续集与同源影片。`
    );
  } else if (pr) {
    parts.push(`PageRank（阻尼 d=${pr.parameters?.damping ?? 0.95}）迭代收敛至全局稳态分布，数值越高说明从种子出发经多跳到达该节点的概率越大。`);
  } else if (rw) {
    parts.push(`随机游走（steps=${rw.parameters?.steps ?? 2} 步）统计种子出发在有限跳数内的平均访问概率，重点刻画局部强关联邻域。`);
  }
  parts.push("该分数仅表示图结构关联强度，不等同于电影质量或个人喜好。");
  return parts.join("");
}

export function getAlgorithmGuide(task, algKey) {
  if (task === "community" && algKey === "kmeans") return ALGORITHM_GUIDES.kmeans_community;
  return ALGORITHM_GUIDES[algKey] || null;
}
