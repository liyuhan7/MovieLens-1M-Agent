"""DeepSeek tool selection and grounded explanations for iteration two."""
import json
import os
import urllib.error
import urllib.request


MODEL = "deepseek-flash"
ENDPOINT = "https://api.deepseek.com/chat/completions"


class ModelUnavailable(Exception):
    pass


def configured():
    return bool(os.environ.get("DEEPSEEK_API_KEY"))


def _chat(messages, *, tools=None, max_tokens=500):
    key = os.environ.get("DEEPSEEK_API_KEY")
    if not key:
        raise ModelUnavailable("未配置 DEEPSEEK_API_KEY，请重新启动项目启动脚本")
    payload = {"model": MODEL, "messages": messages, "thinking": {"type": "disabled"},
               "stream": False, "max_tokens": max_tokens}
    if tools:
        payload.update({"tools": tools, "tool_choice": "auto"})
    request = urllib.request.Request(
        ENDPOINT, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
        method="POST")
    try:
        with urllib.request.urlopen(request, timeout=35) as response:
            data = json.load(response)
    except urllib.error.HTTPError as error:
        raise ModelUnavailable(f"DeepSeek API 返回 HTTP {error.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as error:
        raise ModelUnavailable(f"DeepSeek API 暂不可用（{type(error).__name__}）") from None
    try:
        return data["choices"][0]["message"], data.get("id", ""), data.get("model", MODEL)
    except (KeyError, IndexError, TypeError):
        raise ModelUnavailable("DeepSeek API 未返回有效消息") from None


def _tool(name, description, properties, required=None):
    return {"type": "function", "function": {"name": name, "description": description,
            "parameters": {"type": "object", "properties": properties,
                           "required": required or []}}}


_ID = {"type": "integer", "description": "清洗数据中的正整数 ID"}
_IDS = {"type": "array", "items": _ID, "description": "要分析的用户 ID 列表"}
_DIM = {"type": "integer", "description": "目标维数；未指定则留空"}
_THRESHOLD = {"type": "number", "description": "信息保留率，0 到 1；例如 80% 写 0.8"}
_COMPARE = {"type": "string", "enum": ["kmeans", "dbscan"],
            "description": "降维前后用于对照的聚类算法；未指定用 kmeans"}

TOOLS = {
    "classification": [
        _tool("logistic_regression_tool", "逻辑回归预测用户对电影是否给出至少4分", {"user_id": _ID, "movie_id": _ID}, ["user_id", "movie_id"]),
        _tool("decision_tree_tool", "决策树预测用户对电影是否给出至少4分", {"user_id": _ID, "movie_id": _ID}, ["user_id", "movie_id"]),
    ],
    "clustering": [
        _tool("kmeans_tool", "K-Means 训练期用户偏好分群", {"user_ids": _IDS, "n_clusters": {"type": "integer", "description": "群体数 k"}}, ["user_ids"]),
        _tool("dbscan_tool", "DBSCAN 训练期用户偏好分群和噪声识别", {"user_ids": _IDS, "eps": {"type": "number"}, "min_samples": {"type": "integer"}}, ["user_ids"]),
    ],
    "reduction": [
        _tool("pca_tool", "PCA 降维并比较压缩前后的聚类结果", {"user_ids": _IDS, "dimensions": _DIM, "threshold": _THRESHOLD,
             "clustering_algorithm": _COMPARE, "n_clusters": {"type": "integer"}, "eps": {"type": "number"}, "min_samples": {"type": "integer"}}),
        _tool("truncated_svd_tool", "Truncated SVD 降维并比较压缩前后的聚类结果", {"user_ids": _IDS, "dimensions": _DIM, "threshold": _THRESHOLD,
             "clustering_algorithm": _COMPARE, "n_clusters": {"type": "integer"}, "eps": {"type": "number"}, "min_samples": {"type": "integer"}}),
    ],
}


def plan(task_type, question):
    if task_type not in TOOLS:
        return {"calls": [], "reason": "未知的分析任务类型"}
    system = ("你是 MovieLens 1M 迭代二的分析工具调度 Agent。根据用户的问题选择本次任务允许的工具并提取参数。"
              "只可使用给定工具，不能编造 UserID/MovieID。问题足够明确时必须调用工具；分类需要用户和电影 ID，聚类需要用户 ID，降维的用户 ID 可省略（表示全体合格用户）。若缺少必要的 ID 或要求未提供的算法，"
              "只用一句中文说明所缺输入。未指定具体算法时，分类、聚类或降维任务分别调用给定的两种工具。"
              "多个用户放在 user_ids 数组。降维未指定对照聚类算法时用 kmeans；只在明确要求时填写其他参数。")
    message, request_id, model = _chat([{"role": "system", "content": system},
                                        {"role": "user", "content": f"任务类型：{task_type}\n问题：{question}"}],
                                       tools=TOOLS[task_type], max_tokens=450)
    calls = []
    for call in message.get("tool_calls") or []:
        try:
            calls.append({"name": call["function"]["name"],
                          "arguments": json.loads(call["function"]["arguments"]),
                          "id": call.get("id", "")})
        except (KeyError, TypeError, ValueError):
            raise ModelUnavailable("DeepSeek 返回的工具参数无法解析") from None
    return {"calls": calls, "reason": message.get("content") or "模型未选择分析工具",
            "request_id": request_id, "model": model}


def explain(question, evidence, *, followup=False):
    system = ("你是 MovieLens 1M 迭代二的分析 Agent。用简洁中文回答。只能依据用户提供的已登记工具结果和评价报告，"
              "不能捏造数字、因果解释或外部事实。明确区分模型预测、统计描述与评价指标。"
              "分类预测以已经发生评分为条件；聚类名称不是人工真实标签。若依据不足，直接说无法从本次结果判断。"
              "若证据中 total_result_count 大于已提供的 results 数量，只总结可见结果并说明其余结果须在任务明细查看。"
              "直接回答用户，不要输出 JSON。")
    supplied = json.dumps(evidence, ensure_ascii=False, separators=(",", ":"))
    message, request_id, model = _chat([{"role": "system", "content": system},
                                        {"role": "user", "content": f"{'追问' if followup else '原始问题'}：{question}\n已登记证据：{supplied[:22000]}"}],
                                       max_tokens=450)
    answer = (message.get("content") or "").strip()
    if not answer:
        raise ModelUnavailable("DeepSeek 未返回可读回答")
    return {"answer": answer, "request_id": request_id, "model": model}
