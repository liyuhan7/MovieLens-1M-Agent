# 迭代三 · MovieLens 知识图谱与图分析 Agent

知识图谱接入前两轮的清洗数据、用户画像、群体和降维结果。推荐、社区发现和链接分析共六个工具，统一读取通过校验的训练期图谱。前两轮源码保留在原有目录。

## 运行

在仓库根目录运行。Windows 上使用 Python 3.11+。如需重跑 Hadoop，仓库中迭代二附带的清洗 JAR 需要 Java 17。

```
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r iteration3\requirements.txt
```

已有迭代一和二产物时，将配对文件放到以下目录，或用构建和评价命令的 --upstream 指定包含这两个子目录的路径。替代路径也需写入环境变量 ML_ITER3_UPSTREAM，供 API 使用。

```
outputs/iteration3/upstream/
├── source/
│   ├── ratings.dat
│   ├── users.dat
│   ├── movies.dat
│   └── iteration1-report.json
└── artifacts/
    ├── report.json
    └── models.joblib
```

本机已经用课程原始数据重建了这套产物。新环境可运行以下命令复建。原始数据默认读仓库同级目录的 ml-1m/ml-1m，也可通过 --raw 指定。Runtime 路径用于 Hadoop Windows 本地作业的临时文件，使用纯英文路径。setup_hadoop.ps1 从 Maven Central 下载 Hadoop 3.3.6 客户端及配套 JAR，并从固定提交下载 Windows 本地库。

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\iteration3\setup_hadoop.ps1 -Runtime D:\ml1m-iteration3-runtime
.\.venv\Scripts\python.exe -B -m iteration3.prepare --runtime D:\ml1m-iteration3-runtime --java 'D:\Programming\Java\Java17\bin\java.exe'
```

生成或更新图谱、评价报告，执行验收并启动服务。

```powershell
.\.venv\Scripts\python.exe -B -m iteration3.graph
.\.venv\Scripts\python.exe -B -m iteration3.evaluate
.\.venv\Scripts\python.exe -B -m iteration3.verify
powershell -NoProfile -ExecutionPolicy Bypass -File .\start_iteration3.ps1
```

打开 [本地迭代三页面](http://127.0.0.1:8000/iteration3)。图谱依赖不齐时页面会显示原因。通过表单输入结构化参数可直接运行六个工具。自然语言提取和追问使用迭代二的 DeepSeek 客户端，从 DEEPSEEK_API_KEY 环境变量读取密钥。没有密钥时直接查询仍可用。根地址保留迭代二分析页面。

## 数据与图谱

- T1 = 2002-01-01 00:00 UTC。训练期及图谱只装载不晚于 T1 的评分。
- T2 = 2002-07-01 00:00 UTC。T1 之后到 T2 为验证期，之后为测试期。
- 用户、电影、类型分别由清洗静态表和训练期电影类型生成。用户和电影纳入图谱须有至少一条训练期评分。用户属性来自自愿填写的静态表，时间可用性和真实性未独立核验。
- 评分边包含用户、电影、星级和时间戳。类型边来自电影类型字段。属性或关系的来源、版本及训练截止在图谱报告、节点接口及证据中查阅。迭代二的分类模型登记为前置产物，画像、群体和降维坐标按模型版本接入用户节点。
- 投影的电影间边权由共同高分用户向量的余弦相似度（0.75）和电影类型向量的余弦相似度（0.25）加权。高分定义为至少 4 分。每节点先保留 20 个最强邻居，再将边合并为无向图。
- Hadoop R7 在原始评分清洗时保留同一用户和电影的最新记录。重建程序审计 R7 已丢弃的记录，检查是否有训练期评分被跨 T1 的记录替换。若发生，重新登记一套带训练记录恢复的产物，并保留原 Hadoop 质量报告及口径。

## 六个工具

| 工具 | 实际计算 | 主要参数和输出 |
| --- | --- | --- |
| 基于内容推荐 | 把用户训练期高分历史投影到类型偏好，按与电影类型向量的余弦相似度排序 | UserID、返回数量、排除类型。每项返回历史评分和共同类型。 |
| Item-Item 协同过滤 | 由共同高分用户计算电影余弦相似度，用用户对历史电影的高分加权累积 | 额外支持邻居数。返回产生分数的历史电影和共同高分用户及双方评分。 |
| K-Means | 从电影投影邻接向量提取低维节点表示，用中心点分出电影社区 | 可指定社区数、MovieID 或社区 ID。返回模块度、规模、代表电影和子图。 |
| 凝聚式层次聚类 | 对同一节点表示逐步合并，使用 Ward 准则切分到指定社区数 | 与 K-Means 使用相同投影、节点表示和对照指标。 |
| PageRank | 在归一化电影投影中计算带重启的稳态访问概率 | 可指定返回数量、目标电影、用户或类型及阻尼系数。 |
| 随机游走 | 从同样的种子分布进行有限步概率传播，取每一步访问概率的平均值 | 可指定游走步数。返回排序、概率含义、资源开销和与 PageRank 的 Top-K 重合数。 |

推荐排除训练期已评分的电影，并允许按类型进一步排除。未知 ID、历史不足、候选不足、无连接、未构建或版本不一致均有状态反馈。社区指标衡量图结构。链接分析分数表示图上的访问概率。两项均无人工标注的真值。

## 主要接口

| HTTP | 路径 | 用途 |
| --- | --- | --- |
| GET | /api/graph/status | 版本、实体关系数量、覆盖率和校验状态 |
| GET | /api/graph/nodes/{kind}/{identifier} | 查看 user、movie 或 genre 节点及证据 |
| POST | /api/graph/runs | task 为 recommend、community 或 link。支持结构化参数或 question，缺省 algorithm 时对照两种 |
| GET | /api/graph/runs/{run_id} | 读取已登记结果 |
| GET | /api/graph/runs/{run_id}/download | 下载运行结果 |
| POST | /api/graph/runs/{run_id}/ask | 围绕该结果提问 |
| GET | /api/graph/evaluation | 查看同一图谱及算法版本的验证、测试和参数报告 |

## 评价口径与产物

推荐使用两种算法共同的候选范围。留出期至少 4 分且未在训练期评分的电影为相关项，报告 Recall@K、NDCG@K、覆盖率和耗时。社区比较模块度以及留出期共同高分电影对同社区比例与随机基线的差。链接分析报告探针电影的留出共同高分召回率和全局排序的 Top-K 重合度。验证数据选定邻居数量、社区数、阻尼和游走步数，锁定参数后再生成测试指标。共同高分关系只作为离线评价参照。

| 文件 | 用途 |
| --- | --- |
| outputs/iteration3/graph-report.json | 图谱版本、训练截止、覆盖情况和校验结果 |
| outputs/iteration3/graph.joblib | 已校验的节点、关系及图投影 |
| outputs/iteration3/evaluation.json | 两种算法各自的验证、测试、参数和开销 |
| outputs/iteration3/runs/ | 已登记的实际查询结果和证据 |

报告和数据由运行命令生成，保存在本地 outputs。展示时可依次查看图谱版本与校验、为 UserID 344 推荐十部电影并排除 Horror、查询 MovieID 1 的社区子图、对照 MovieID 1 的链接分析。每种工具需能说明输入输出、使用的图关系、计算逻辑和参数作用。

## 本机全量实测

图谱版本 kg-96e3fd05b4dcccc9 包含 6,038 个用户、3,645 部电影和 18 个类型。图谱仅纳入 961,281 条训练期评分，包含 6,075 条电影类型边和 57,319 条电影投影边。R7 审计核对 45,356 条去重记录，发现 0 对跨 T1 覆盖。

| 任务 | 算法 | 测试期或固定图谱指标 |
| --- | --- | --- |
| 推荐 | 基于内容 | Recall@10 0.00537，NDCG@10 0.01304 |
| 推荐 | Item-Item | Recall@10 0.07426，NDCG@10 0.13266 |
| 社区 | K-Means | 模块度 0.64877，共同高分电影同社区比例高于规模基线 0.09605 |
| 社区 | 凝聚式层次聚类 | 模块度 0.61353，共同高分电影同社区比例高于规模基线 0.04388 |
| 链接 | PageRank | 共同高分召回率@10 0.02172 |
| 链接 | 随机游走 | 共同高分召回率@10 0.02646 |

验证期选定 Item-Item 邻居数 40，社区数 6，PageRank 阻尼 0.95，随机游走 2 步。推荐测试包含 359 位可评价用户，链接测试包含 28 部探针电影。
