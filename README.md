# MovieLens 智能分析助手

基于 MovieLens 1M 数据集的统一大数据分析 Agent 系统。在单一服务与单页对话画布界面中，将 **Hadoop MapReduce 数据清洗与五维质量评估**、**用户高分预测 / 偏好分群 / 画像降维**，以及**电影知识图谱构建、个性化推荐、电影社区发现与链接分析**整合成一条版本强绑定的完整分析链路。

## 快速开始

在 Windows PowerShell 中进入仓库根目录（需 Python 3.11+）：

```powershell
# 1. 安装统一依赖（如已建好 .venv 可跳过）
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 2. 运行全链路自动化验收
.\.venv\Scripts\python.exe -B -m movielens_agent.verify

# 3. 启动统一 Agent 服务
powershell -NoProfile -ExecutionPolicy Bypass -File .\start_agent.ps1
```

启动后访问 <http://127.0.0.1:8000/>。
- 在 Windows 用户环境变量中配置 `DEEPSEEK_API_KEY` 后，可直接在左侧对话框以自然语言发起分析、单句组合多任务或围绕结果连续追问；
- 未配置密钥时，自然语言入口会如实返回 `MODEL_UNAVAILABLE`，点击欢迎区快捷场景或展开「工具参数」面板即可直接调用全部 13 个真实算法与数据工具。

## 从原始数据全量重建

如在新环境中从原始 `data/{ratings,users,movies}.dat` 起步，按数据血缘依次执行：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\setup_hadoop.ps1
.\.venv\Scripts\python.exe -B -m movielens_agent.cleaning    # Hadoop 本地清洗、五维评分与 R7 跨期审计
.\.venv\Scripts\python.exe -B -m movielens_agent.analytics   # 分类、聚类、降维训练与模型登记
.\.venv\Scripts\python.exe -B -m movielens_agent.graph       # 训练期电影知识图谱构建与 7 项校验
.\.venv\Scripts\python.exe -B -m movielens_agent.evaluate    # 验证期选参与测试期一次性离线评价
```

详细环境要求（JDK 17、Hadoop 3.3.6 客户端依赖及可选 HDFS/YARN 治理集群）见 [docs/运行与部署说明.md](docs/运行与部署说明.md)。

## 统一仓库结构

```text
ml-1m/
├── movielens_agent/                 # 统一业务主包（清洗、分析、图谱、调度、Web）
│   ├── config.py                    # 路径、T1/T2 时间边界、JDK 17 / Hadoop 运行时探测
│   ├── provenance.py                # SHA-256、原子落盘、统一业务状态异常
│   ├── cleaning.py                  # Hadoop 本地清洗、R7 审计、五维评估与数据样例
│   ├── analytics.py                 # 分类 / 聚类 / 降维训练、推理与二维散点 SVG
│   ├── graph.py                     # 训练期知识图谱构建、7 项校验与电影投影
│   ├── graph_tools.py               # 推荐、社区发现、链接分析 6 个图工具
│   ├── evaluate.py                  # 验证期选参与测试期离线评价
│   ├── llm.py                       # DeepSeek 统一客户端、13 工具路由与有据解读
│   ├── orchestrator.py              # 门禁校验、双算法自动补全、运行登记与实体档案
│   ├── server.py                    # 唯一 FastAPI 服务入口
│   ├── verify.py                    # 全链路自动化验收
│   └── static/                      # 统一单页 Agent 前端（index.html / app.css / app.js）
├── hadoop/                          # MapReduce Java 源码与构建脚本
├── pipeline/                        # Hadoop 作业编排（local / YARN）
├── governance/ metadata/ storage/ schemas/ runtime/  # 可选企业级 HDFS/YARN/MySQL 治理基础设施
├── data/                            # 原始数据（不入库）与探查脚本
├── docs/                            # 统一系统文档与专题报告
├── tests/                           # 治理与契约回归测试
├── outputs/workspace/               # 统一本地运行产物（cleaning / analytics / graph / runs）
├── requirements.txt                 # 唯一 Python 依赖清单
├── setup_hadoop.ps1                 # Hadoop 本地客户端依赖初始化
└── start_agent.ps1                  # 唯一启动脚本
```

## 当前已登记实测结果

时间切分统一固定为：`T1 = 2002-01-01T00:00:00Z`（训练期 `961,281` 条评分），`T2 = 2002-07-01T00:00:00Z`（验证期 `14,391` 条，测试期 `12,673` 条）。知识图谱包含 `6,038` 位用户、`3,645` 部电影、`18` 种类型、`961,281` 条训练期评分边、`6,075` 条类型边与 `57,319` 条电影投影边，7 项图校验全部通过且 R7 跨 `T1` 覆盖为 `0` 对。

| 能力领域 | 实现工具 / 算法 | 实测核心指标 |
| --- | --- | --- |
| 数据清洗与质量评估 | Hadoop MapReduce 12 作业管线 | 数据集综合质量分 `93.39 → 99.97`；有效评分 `988,345` 条 |
| 高分评分预测 | 逻辑回归 / 决策树 | 测试期 ROC-AUC：`0.77090` / `0.77396`；F1：`0.73918` / `0.74333` |
| 用户偏好分群 | K-Means (`k=8`) / DBSCAN (`eps=2.5`) | 轮廓系数：`0.07120` / `0.32965`（DBSCAN 噪声比 `0.43652`） |
| 用户画像降维 | PCA / Truncated SVD（21 → 2 维） | 解释方差：`0.41242` / `0.34203`；聚类一致 ARI：`0.50688` / `0.43811` |
| 电影个性化推荐 | 基于内容 / Item-Item 协同过滤 | 测试期 NDCG@10：`0.01304` / `0.13266`；Recall@10：`0.00537` / `0.07426` |
| 电影社区发现 | K-Means / 凝聚式层次聚类（6 社区） | 图模块度：`0.64877` / `0.61353`；留出同社区超基线 `+0.09605` / `+0.04388` |
| 电影链接分析 | PageRank (`d=0.95`) / 随机游走 (`2` 步) | 测试期共同高分召回率@10：`0.02172` / `0.02646` |

## 文档导航

| 文档 | 内容说明 |
| --- | --- |
| [docs/系统架构与接口契约.md](docs/系统架构与接口契约.md) | 统一分层架构、模块边界、产物版本血缘链、13 工具与 REST/Agent 接口契约 |
| [docs/数据治理与质量评估.md](docs/数据治理与质量评估.md) | Hadoop 清洗规则、五维评分口径、异常处置明细与 R7 跨期审计 |
| [docs/算法设计与实测报告.md](docs/算法设计与实测报告.md) | 全部 6 类分析与图算法的选型依据、验证选参、测试评价、资源开销与局限 |
| [docs/运行与部署说明.md](docs/运行与部署说明.md) | 环境配置、全量重建步骤、验收命令与可选治理集群部署说明 |
| [docs/README.md](docs/README.md) | 完整文档索引（含治理底层设计与原始参考资料） |
