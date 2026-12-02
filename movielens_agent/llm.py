"""Single DeepSeek LLM client, unified 13-tool router, and grounded explainer."""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from movielens_agent.config import GENRES, workspace_dir
from movielens_agent.provenance import read_json, write_json

MODEL = "deepseek-flash"
ENDPOINT = "https://api.deepseek.com/chat/completions"


class ModelUnavailable(Exception):
    """Raised when the external LLM API key is missing or unreachable."""


def config_file() -> Path:
    return workspace_dir() / "llm_config.json"


def _normalize_endpoint(raw: str | None) -> str:
    url = (raw or "").strip()
    if not url:
        return ENDPOINT
    if not (url.startswith("http://") or url.startswith("https://")):
        raise ValueError("接口地址须以 http:// 或 https:// 开头")
    url = url.rstrip("/")
    if not url.endswith("/chat/completions"):
        url = f"{url}/chat/completions"
    return url


def _load_runtime_config() -> dict[str, str]:
    path = config_file()
    if not path.is_file():
        return {}
    try:
        data = read_json(path)
        return {k: str(v) for k, v in data.items() if isinstance(v, str)} if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _resolve_settings() -> dict[str, str]:
    rt = _load_runtime_config()
    rt_key = rt.get("api_key", "").strip()
    env_key = (os.environ.get("DEEPSEEK_API_KEY") or "").strip()
    key = rt_key or env_key
    source = "runtime" if rt_key else "env" if env_key else "none"
    model = (rt.get("model") or os.environ.get("DEEPSEEK_MODEL") or MODEL).strip()
    endpoint = (rt.get("endpoint") or os.environ.get("DEEPSEEK_ENDPOINT") or ENDPOINT).strip()
    return {"api_key": key, "key_source": source, "model": model, "endpoint": endpoint}


def _mask_key(key: str) -> str | None:
    if not key:
        return None
    if len(key) <= 8:
        return "****" + key[-2:]
    return key[:3] + "****" + key[-4:]


def public_config() -> dict[str, Any]:
    s = _resolve_settings()
    return {
        "configured": bool(s["api_key"]),
        "model": s["model"],
        "endpoint": s["endpoint"],
        "key_source": s["key_source"],
        "key_masked": _mask_key(s["api_key"]),
    }


def save_config(
    *,
    api_key: str | None = None,
    model: str | None = None,
    endpoint: str | None = None,
    clear_key: bool = False,
) -> dict[str, Any]:
    current = _load_runtime_config()
    if clear_key:
        current.pop("api_key", None)
    elif api_key is not None and api_key.strip():
        current["api_key"] = api_key.strip()

    if model is not None:
        cleaned_model = model.strip()
        if not cleaned_model:
            raise ValueError("模型名称不能为空")
        current["model"] = cleaned_model

    if endpoint is not None:
        current["endpoint"] = _normalize_endpoint(endpoint)

    write_json(config_file(), current)
    return public_config()


def configured() -> bool:
    return bool(_resolve_settings()["api_key"])


def _send_completion(
    messages: list[dict[str, Any]],
    *,
    api_key: str,
    model: str,
    endpoint: str,
    tools: list[dict[str, Any]] | None = None,
    max_tokens: int = 550,
    timeout: int = 35,
):
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "stream": False,
        "max_tokens": max_tokens,
    }
    if "deepseek" in endpoint.lower() or "deepseek" in model.lower():
        payload["thinking"] = {"type": "disabled"}
    if tools:
        payload.update({"tools": tools, "tool_choice": "auto"})
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": "Bearer " + api_key, "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.load(resp)
    except urllib.error.HTTPError as err:
        raise ModelUnavailable(f"模型接口返回 HTTP {err.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as err:
        raise ModelUnavailable(f"模型接口暂不可用（{type(err).__name__}）") from None
    try:
        return data["choices"][0]["message"], data.get("id", ""), data.get("model", model)
    except (KeyError, IndexError, TypeError):
        raise ModelUnavailable("模型接口未返回有效消息") from None


def test_connection(
    *,
    api_key: str | None = None,
    model: str | None = None,
    endpoint: str | None = None,
) -> dict[str, Any]:
    s = _resolve_settings()
    use_key = (api_key or "").strip() or s["api_key"]
    if not use_key:
        raise ModelUnavailable("请先填写 API Key")
    use_model = (model or "").strip() or s["model"]
    use_endpoint = _normalize_endpoint(endpoint) if endpoint is not None else s["endpoint"]
    started = time.perf_counter()
    _, _, actual_model = _send_completion(
        [{"role": "user", "content": "ping"}],
        api_key=use_key,
        model=use_model,
        endpoint=use_endpoint,
        max_tokens=8,
        timeout=20,
    )
    return {
        "ok": True,
        "model": actual_model or use_model,
        "latency_ms": round((time.perf_counter() - started) * 1000),
    }


def _chat(messages: list[dict[str, Any]], *, tools: list[dict[str, Any]] | None = None, max_tokens: int = 550):
    s = _resolve_settings()
    if not s["api_key"]:
        raise ModelUnavailable("未配置大模型 API Key，请点击右上角「模型配置」填写，或使用「参数面板」直调真实工具")
    return _send_completion(
        messages,
        api_key=s["api_key"],
        model=s["model"],
        endpoint=s["endpoint"],
        tools=tools,
        max_tokens=max_tokens,
    )


def _tool(name: str, description: str, properties: dict, required: list[str] | None = None) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": properties, "required": required or []},
        },
    }


_POS_INT = {"type": "integer", "description": "正整数 ID"}
_USER_IDS = {"type": "array", "items": _POS_INT, "description": "目标用户 ID 列表"}
_GENRE_ENUM = {"type": "string", "enum": list(GENRES), "description": "MovieLens 英文电影类型名"}

UNIFIED_TOOLS = [
    _tool(
        "cleaning_report_tool",
        "查看已登记的 Hadoop 数据清洗与五维质量评估报告、异常处置明细及清洗后数据样例",
        {"table": {"type": "string", "enum": ["all", "ratings", "users", "movies"]}},
    ),
    _tool("logistic_regression_tool", "使用逻辑回归预测指定用户在对指定电影评分时是否给出至少 4 分", {"user_id": _POS_INT, "movie_id": _POS_INT}, ["user_id", "movie_id"]),
    _tool("decision_tree_tool", "使用决策树预测指定用户在对指定电影评分时是否给出至少 4 分", {"user_id": _POS_INT, "movie_id": _POS_INT}, ["user_id", "movie_id"]),
    _tool("kmeans_cluster_tool", "使用 K-Means 对用户训练期观影偏好进行分群并给出群体摘要", {"user_ids": _USER_IDS, "n_clusters": {"type": "integer"}}, ["user_ids"]),
    _tool("dbscan_cluster_tool", "使用 DBSCAN 对用户训练期观影偏好进行分群并识别离群噪声点", {"user_ids": _USER_IDS, "eps": {"type": "number"}, "min_samples": {"type": "integer"}}, ["user_ids"]),
    _tool(
        "pca_reduction_tool",
        "使用 PCA 压缩用户偏好画像并比较降维前后的聚类结果与开销",
        {"user_ids": _USER_IDS, "dimensions": {"type": "integer"}, "threshold": {"type": "number"}, "clustering_algorithm": {"type": "string", "enum": ["kmeans", "dbscan"]}, "n_clusters": {"type": "integer"}, "eps": {"type": "number"}, "min_samples": {"type": "integer"}},
    ),
    _tool(
        "truncated_svd_reduction_tool",
        "使用 Truncated SVD 压缩用户偏好画像并比较降维前后的聚类结果与开销",
        {"user_ids": _USER_IDS, "dimensions": {"type": "integer"}, "threshold": {"type": "number"}, "clustering_algorithm": {"type": "string", "enum": ["kmeans", "dbscan"]}, "n_clusters": {"type": "integer"}, "eps": {"type": "number"}, "min_samples": {"type": "integer"}},
    ),
    _tool("content_recommend_tool", "基于知识图谱中的历史高分和电影类型关系，使用基于内容推荐为目标用户推荐电影", {"user_id": _POS_INT, "count": {"type": "integer"}, "exclude_genres": {"type": "array", "items": _GENRE_ENUM}}, ["user_id"]),
    _tool("item_item_recommend_tool", "基于知识图谱的共同高分用户关系，使用 Item-Item 协同过滤为目标用户推荐电影", {"user_id": _POS_INT, "count": {"type": "integer"}, "exclude_genres": {"type": "array", "items": _GENRE_ENUM}, "neighbors": {"type": "integer"}}, ["user_id"]),
    _tool("community_kmeans_tool", "在电影知识图谱投影上使用基于节点相似度的 K-Means 发现电影社区与代表性子图", {"movie_id": _POS_INT, "community_id": {"type": "integer"}, "communities": {"type": "integer"}}),
    _tool("community_agglomerative_tool", "在电影知识图谱投影上使用凝聚式层次聚类发现电影社区与代表性子图", {"movie_id": _POS_INT, "community_id": {"type": "integer"}, "communities": {"type": "integer"}}),
    _tool("pagerank_link_tool", "在电影知识图谱投影上运行 PageRank 分析电影节点重要性或与指定电影、用户、类型的关联排序", {"movie_id": _POS_INT, "user_id": _POS_INT, "genre": _GENRE_ENUM, "count": {"type": "integer"}, "damping": {"type": "number"}}),
    _tool("random_walk_link_tool", "在电影知识图谱投影上运行有限步随机游走分析电影节点重要性或关联排序", {"movie_id": _POS_INT, "user_id": _POS_INT, "genre": _GENRE_ENUM, "count": {"type": "integer"}, "steps": {"type": "integer"}}),
]

TOOL_TASK_MAP = {
    "cleaning_report_tool": ("cleaning", "hadoop_clean"),
    "logistic_regression_tool": ("classification", "logistic_regression"),
    "decision_tree_tool": ("classification", "decision_tree"),
    "kmeans_cluster_tool": ("clustering", "kmeans"),
    "dbscan_cluster_tool": ("clustering", "dbscan"),
    "pca_reduction_tool": ("reduction", "pca"),
    "truncated_svd_reduction_tool": ("reduction", "truncated_svd"),
    "content_recommend_tool": ("recommend", "content"),
    "item_item_recommend_tool": ("recommend", "item_item"),
    "community_kmeans_tool": ("community", "kmeans"),
    "community_agglomerative_tool": ("community", "agglomerative"),
    "pagerank_link_tool": ("link", "pagerank"),
    "random_walk_link_tool": ("link", "random_walk"),
}


def plan(question: str, context: dict[str, Any] | None = None) -> dict[str, Any]:
    ctx_note = ""
    if context:
        parts = []
        if context.get("last_user_id"):
            parts.append(f"最近关注的用户 ID：{context['last_user_id']}")
        if context.get("last_movie_id"):
            parts.append(f"最近关注的电影 ID：{context['last_movie_id']}")
        if context.get("last_genre"):
            parts.append(f"最近关注的电影类型：{context['last_genre']}")
        if parts:
            ctx_note = "\n当前会话上下文（仅在用户使用指代词时参考）：" + "；".join(parts)

    system = (
        "你是 MovieLens 智能分析助手的工具调度模块。请根据用户的自然语言需求选择最匹配的一个或多个真实工具并提取参数。\n"
        "严格遵守：\n"
        "1. 只能调用给定工具，绝不编造 UserID 或 MovieID；若缺少必填 ID 或要求未实现的算法，不要调用工具，用一句简洁中文说明所缺信息。\n"
        "2. 同一类分析任务若用户未点名单一算法，请同时调用该任务对应的两种算法进行对照。\n"
        "3. 中文类型请转换为 MovieLens 英文类型名（如恐怖片->Horror、喜剧->Comedy、动作->Action、剧情->Drama、科幻->Sci-Fi、爱情->Romance、惊悚->Thriller、战争->War、动画->Animation、犯罪->Crime）。\n"
        "4. 不要在回复中使用任何阶段或迭代编号。"
    )
    message, request_id, model = _chat(
        [{"role": "system", "content": system}, {"role": "user", "content": f"用户问题：{question}{ctx_note}"}],
        tools=UNIFIED_TOOLS,
        max_tokens=600,
    )
    calls = []
    for call in message.get("tool_calls") or []:
        try:
            fn = call["function"]
            name = fn["name"]
            args = json.loads(fn["arguments"]) if fn.get("arguments") else {}
            if name in TOOL_TASK_MAP and isinstance(args, dict):
                calls.append({"name": name, "arguments": args, "id": call.get("id", "")})
        except (KeyError, TypeError, ValueError):
            raise ModelUnavailable("大模型返回的工具参数无法解析") from None
    return {
        "calls": calls,
        "reason": (message.get("content") or "未识别出可执行的具体分析工具，请补充目标用户、电影或分析任务").strip(),
        "request_id": request_id,
        "model": model,
    }


def explain(question: str, evidence: dict[str, Any], *, followup: bool = False) -> dict[str, Any]:
    system = (
        "你是 MovieLens 智能分析助手。请用清晰、克制的中文直接回答用户。\n"
        "严格遵守：\n"
        "1. 只能依据提供的已登记工具结果和系统报告，绝不捏造数字、因果关系或外部事实。\n"
        "2. 明确区分清洗事实、模型预测、统计描述、图结构指标和网络分数：\n"
        "   - 数据清洗中区分修复、去重与隔离，不得把删除或隔离等同于修复；\n"
        "   - 分类结果以已经发生评分为条件；\n"
        "   - 用户群体与电影社区均为无监督划分，无人工真实标签；\n"
        "   - 链接分析分数仅表示图投影上的游走访问概率，不能等同于电影质量或用户喜好。\n"
        "3. 不使用阶段或迭代编号；不输出原始 JSON。\n"
        "4. 若证据不足以回答追问，直接说明无法从本次已登记结果判断。"
    )
    payload = json.dumps(evidence, ensure_ascii=False, separators=(",", ":"))
    prefix = "追问" if followup else "用户问题"
    message, request_id, model = _chat(
        [{"role": "system", "content": system}, {"role": "user", "content": f"{prefix}：{question}\n已登记结果与依据：{payload[:22000]}"}],
        max_tokens=550,
    )
    answer = (message.get("content") or "").strip()
    if not answer:
        raise ModelUnavailable("大模型未返回可读回答")
    return {"answer": answer, "request_id": request_id, "model": model}
