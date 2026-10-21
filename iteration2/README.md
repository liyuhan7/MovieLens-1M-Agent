# 迭代二：分类、聚类、降维与分析 Agent

## 运行

在 `MovieLens-1M-Agent` 目录执行：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\start_iteration2.ps1
```

打开 <http://127.0.0.1:8000/>。脚本在模型缺失或清洗数据更新时自动训练。本机已有本次训练产物；云端仓库仅保存代码、Hadoop 清洗报告及算法评价报告。MovieLens 数据、模型缓存和运行日志不会上传。新环境需先将原始 `ml-1m` 数据放在同级目录的 `ml-1m/ml-1m/`，运行 `python iteration2/reclean.py`，再执行启动脚本。清洗脚本使用 Hadoop 3.3.6 local 模式及 JDK 8，默认读取本机 `D:/ml1m-hadoop/hadoop-3.3.6` 和 `D:/ml1m-java`。分析服务只需要 Python，缺少依赖时脚本会安装 `iteration2/requirements.txt`。自然语言分析与追问调用 DeepSeek 大模型：模型选择六个已实现算法工具并提取参数，工具返回真实结果后由模型给出中文解读。密钥从 Windows 用户环境变量 `DEEPSEEK_API_KEY` 读取，启动脚本会自动加载；不要把密钥写入项目文件。

## 数据与时间边界

本次从 `..\..\ml-1m\ml-1m` 原始数据重新运行了仓库中的 Hadoop MapReduce 清洗与五维评分代码，使用 Hadoop 3.3.6 **local 模式**，没有声称使用 YARN。结果在 `source/`，Hadoop 作业记录和质量评分在 `source/iteration1-report.json`，逐作业日志在 `logs/`。Windows 本地模式无法创建分布式缓存符号链接，因此给原有 Mapper 增加了从缓存原始 URI 读取的回退；清洗规则未改。

| 项目 | 本次结果 |
| --- | ---: |
| 清洗任务 / 数据版本 | `iteration2-fresh-clean` / `clean-iteration2-fresh-clean` |
| 原始 / 清洗后评分 | 1,150,241 / 988,345 |
| 原始 / 清洗后用户 | 6,946 / 6,112 |
| 原始 / 清洗后电影 | 4,465 / 3,858 |
| T1 / T2 | 2002-01-01 / 2002-07-01，UTC |
| 训练 / 验证 / 测试评分 | 961,281 / 14,391 / 12,673 |
| 规则 / 指标版本 | `rules-v2.0` / `metrics-v2.1` |
| 迭代二模型版本 | `iter2-ad5a1bb7d330` |

训练期包括时间戳不晚于 T1 的评分；验证期为 T1 之后至 T2，测试期在 T2 之后。训练和画像只读取训练期。若清洗报告、文件或切分计数不一致，训练直接失败，不生成模型。模型版本绑定本次清洗数据和训练代码。测试期仅在参数从验证结果选定后评价一次。

## 算法与实测结果

分类预测的是**已发生评分时是否达到 4 分**。26 维特征包含用户属性、电影年份与类型、评分事件之前的用户和电影历史计数及均分；验证和测试特征的历史统计冻结于 T1。逻辑回归与决策树各比较两个参数配置，用验证期 ROC-AUC 选择，以下为测试期结果。

| 算法 | 选定参数 | Accuracy | F1 | ROC-AUC | Log Loss |
| --- | --- | ---: | ---: | ---: | ---: |
| 逻辑回归 | `C=0.1` | 0.69557 | 0.73918 | 0.77090 | 0.57948 |
| 决策树 | `max_depth=10, min_samples_leaf=200` | 0.69920 | 0.74333 | 0.77396 | 0.57575 |

聚类使用 18 类电影偏好加评分次数、均值和离散度，共 21 维。训练期评分少于 20 条的用户不分群；合格用户 6,002 人。K-Means 在 `k=4/6/8` 中按时间验证期评分误差选择 `k=8`，验证误差 0.04720；训练期轮廓系数 0.07120。DBSCAN 在 `eps=2.5/3.5/4.5` 中按时间验证期评分误差选择 `eps=2.5, min_samples=12`，得到 2 个群体，噪声比例 0.43652；非噪声点轮廓系数 0.32965。群体摘要来自各群训练期类型偏好，不代表真实标签。

降维对同一份经过方差缩放的 21 维画像分别运行 PCA 与 Truncated SVD，目标均为 2 维。PCA 内部中心化，Truncated SVD 不中心化。压缩后使用选定的 K-Means 群体数 8，重新聚类并与原始画像比较。

| 算法 | 解释方差比例 | 重构 RMSE | 二维轮廓系数 | 与原群体 ARI / NMI |
| --- | ---: | ---: | ---: | ---: |
| PCA | 0.41242 | 0.76654 | 0.33099 | 0.50688 / 0.55809 |
| Truncated SVD | 0.34203 | 0.81153 | 0.33124 | 0.43811 / 0.50670 |

原始画像 K-Means 轮廓系数为 0.07120。图中坐标、具体参数、训练时间及矩阵/模型字节数均保存在 `artifacts/report.json` 与 `artifacts/models.joblib`。聚类模型只在训练期画像上拟合；参数由时间验证期评分误差选择，并记录在 `validation_selection`。分类参数由时间验证期 ROC-AUC 选择。二维轮廓系数提高不表示真实群体更准确；ARI/NMI 只衡量与原始聚类的一致性。

## Agent 工具与接口

六个独立算法工具是 `logistic_regression_tool`、`decision_tree_tool`、`kmeans_tool`、`dbscan_tool`、`pca_tool` 和 `truncated_svd_tool`。自然语言入口 `POST /api/analysis/runs` 会解析任务、用户集合及参数；不指定算法时调用对应的两种算法，并保存任务结果。聚类支持 `k`、`eps`、`min_samples`；降维支持目标维数或信息保留率，也支持指定用于前后对照的 K-Means / DBSCAN 及对应参数。模型服务不可用时自然语言入口会返回 `MODEL_UNAVAILABLE`，不伪装成本地模型回答；独立算法接口仍可使用。按需计算的群体标签、降维模型及坐标也保存到 `artifacts/` 并登记结果版本。主要接口：

| 接口 | 用途 |
| --- | --- |
| `POST /api/analysis/predictions` | `user_id, movie_id, algorithm`，返回类别、概率、参数、版本和指标 |
| `GET /api/analysis/clusters/{user_id}?algorithm=kmeans` | 群体、摘要、噪声标记和指标 |
| `GET /api/analysis/profiles/{user_id}` | 训练期用户画像样例 |
| `POST /api/analysis/runs` | 自然语言任务，返回任务 ID |
| `GET /api/analysis/runs/{id}` | 状态、阶段和结果 |
| `GET /api/analysis/runs/{id}/report` | 查询结果与完整评价报告 |
| `POST /api/analysis/runs/{id}/ask` | 基于已登记结果追问 |
| `GET /api/analysis/reductions/{algorithm}/coordinates?analysis_run_id={id}` | 真实二维坐标 |
| `GET /api/analysis/reductions/{algorithm}/plot.svg?analysis_run_id={id}` | 二维图 |

未知 ID、历史不足、模型缺失、无效算法和版本不一致均返回明确状态。测试指标、统计描述和预测概率在前端分开显示；未验证推测不会作为事实返回。完整参数与指标以 JSON 报告为准。
