"""Unified task orchestrator: gating, execution, entity resolution, run storage, and reports."""
from __future__ import annotations

import re
import time
import uuid
from html import escape
from typing import Any, Literal

import numpy as np

from movielens_agent import analytics, cleaning, graph_tools, llm
from movielens_agent.config import (
    AGE_LABELS,
    ALG_NAMES,
    GENRES,
    GENRE_ZH,
    OCCUPATION_LABELS,
    TASK_ALGORITHMS,
    TASK_NAMES,
    analytics_dir,
    runs_dir,
)
from movielens_agent.provenance import ServiceUnavailable, read_json, write_json


def system_status() -> dict[str, Any]:
    clean_state = cleaning.inspect_cleaning()
    analytics_state = analytics.inspect_analytics(clean_state)
    graph_state = graph_tools.inspect_graph()
    return {
        "status": "READY" if all(x["status"] == "READY" for x in (clean_state, analytics_state, graph_state)) else "DEGRADED",
        "llm_configured": llm.configured(),
        "llm": llm.public_config(),
        "cleaning": clean_state,
        "analytics": analytics_state,
        "graph": graph_state,
        "genres": [{"key": g, "label": GENRE_ZH.get(g, g)} for g in GENRES],
    }


def _ensure_cleaning_ready() -> dict[str, Any]:
    state = cleaning.inspect_cleaning()
    if state["status"] != "READY":
        raise ServiceUnavailable(state["status"], state.get("reason", "清洗数据不可用"))
    return state


def _ensure_analytics_ready() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    clean_state = _ensure_cleaning_ready()
    analytics_state = analytics.inspect_analytics(clean_state)
    if analytics_state["status"] != "READY":
        raise ServiceUnavailable(analytics_state["status"], analytics_state.get("reason", "用户分析模型不可用"))
    report, data = analytics.load_artifacts()
    return clean_state, analytics_state, {"report": report, "data": data}


def select_algorithms(task: str, question: str | None, explicit_alg: str | None) -> list[str]:
    allowed = list(TASK_ALGORITHMS[task])
    if explicit_alg:
        if explicit_alg not in allowed:
            raise ServiceUnavailable("INVALID_PARAMETER", f"{TASK_NAMES[task]}不支持算法 {explicit_alg}")
        return [explicit_alg]
    if not question:
        return allowed
    q = question.lower()
    if task == "classification":
        lr, dt = ("逻辑回归" in q or "logistic" in q), ("决策树" in q or "decision" in q)
        if lr and not dt:
            return ["logistic_regression"]
        if dt and not lr:
            return ["decision_tree"]
    elif task == "clustering":
        km, db = ("k-means" in q or "kmeans" in q), ("dbscan" in q)
        if km and not db:
            return ["kmeans"]
        if db and not km:
            return ["dbscan"]
    elif task == "reduction":
        p, s = ("pca" in q), ("svd" in q)
        if p and not s:
            return ["pca"]
        if s and not p:
            return ["truncated_svd"]
    elif task == "recommend":
        c = "基于内容" in q or "内容推荐" in q or "content" in q
        i = "协同过滤" in q or "item-item" in q or "item_item" in q
        if c and not i:
            return ["content"]
        if i and not c:
            return ["item_item"]
    elif task == "community":
        km = "k-means" in q or "kmeans" in q
        ag = "凝聚" in q or "层次聚类" in q or "agglomerative" in q
        if km and not ag:
            return ["kmeans"]
        if ag and not km:
            return ["agglomerative"]
    elif task == "link":
        pr = "pagerank" in q
        rw = "随机游走" in q or "random_walk" in q or "random walk" in q
        if pr and not rw:
            return ["pagerank"]
        if rw and not pr:
            return ["random_walk"]
    return allowed


def _execute_task(task: str, algorithms: list[str], params: dict[str, Any], *, run_id: str) -> dict[str, Any]:
    started = time.perf_counter()

    if task == "cleaning":
        clean_state = _ensure_cleaning_ready()
        table = params.get("table", "all")
        samples = {t: cleaning.read_cleaned_samples(t, limit=6) for t in ("ratings", "users", "movies")}
        return {
            "task": "cleaning",
            "title": TASK_NAMES["cleaning"],
            "status": "SUCCESS",
            "algorithms": ["hadoop_clean"],
            "table_filter": table,
            "cleaning": clean_state,
            "samples": samples,
            "results": [{
                "algorithm": "hadoop_clean",
                "status": "SUCCESS",
                "dataset_composite": clean_state["dataset_composite"],
                "row_change": clean_state["row_change"],
                "job_count": clean_state["job_count"],
                "elapsed_seconds": round(time.perf_counter() - started, 5),
            }],
            "versions": {
                "data_version": clean_state["data_version"],
                "rule_version": clean_state["rule_version"],
                "metric_version": clean_state["metric_version"],
                "split": clean_state["split"],
            },
            "limitations": clean_state["limitations"],
        }

    if task in {"classification", "clustering", "reduction"}:
        clean_state, _, bundle = _ensure_analytics_ready()
        report = bundle["report"]
        results: list[dict[str, Any]] = []
        requested_user_ids = None
        plot_urls: dict[str, str] = {}

        if task == "classification":
            uid, mid = params.get("user_id"), params.get("movie_id")
            if not isinstance(uid, int) or uid <= 0 or not isinstance(mid, int) or mid <= 0:
                raise ServiceUnavailable("INVALID_PARAMETER", "高分预测需要有效的正整数 UserID 和 MovieID")
            for alg in algorithms:
                results.append(analytics.predict(uid, mid, alg))
        elif task == "clustering":
            uids = params.get("user_ids") or ([params["user_id"]] if params.get("user_id") else None)
            if not isinstance(uids, list) or not uids or any(not isinstance(u, int) or u <= 0 for u in uids):
                raise ServiceUnavailable("INVALID_PARAMETER", "用户分群需要至少一个有效的正整数 UserID")
            requested_user_ids = list(dict.fromkeys(uids[:100]))
            for alg in algorithms:
                for uid in requested_user_ids:
                    if alg == "kmeans":
                        results.append(analytics.cluster(uid, "kmeans", n_clusters=params.get("n_clusters")))
                    else:
                        results.append(analytics.cluster(uid, "dbscan", eps=params.get("eps"), min_samples=params.get("min_samples")))
        else:
            uids = params.get("user_ids") or ([params["user_id"]] if params.get("user_id") else None)
            if uids is not None:
                if not isinstance(uids, list) or not uids or any(not isinstance(u, int) or u <= 0 for u in uids):
                    raise ServiceUnavailable("INVALID_PARAMETER", "降维用户列表无效")
                requested_user_ids = list(dict.fromkeys(uids[:100]))
            for alg in algorithms:
                res = analytics.reduction(
                    alg,
                    user_ids=requested_user_ids,
                    dimensions=params.get("dimensions"),
                    threshold=params.get("threshold"),
                    clustering_algorithm=params.get("clustering_algorithm") or "kmeans",
                    n_clusters=params.get("n_clusters"),
                    eps=params.get("eps"),
                    min_samples=params.get("min_samples"),
                )
                results.append(res)
                if res.get("status") == "SUCCESS":
                    plot_urls[alg] = f"/api/agent/runs/{run_id}/plot/{alg}.svg"

        succeeded = sum(item.get("status") == "SUCCESS" for item in results)
        status = "SUCCESS" if succeeded == len(results) else "PARTIAL" if succeeded else results[0].get("status", "FAILED")
        reason = None if status == "SUCCESS" else next((i.get("reason") for i in results if i.get("status") != "SUCCESS"), "任务未全部成功")
        comparison = None
        if task == "classification" and succeeded == 2:
            p0, p1 = results[0]["result"]["positive_probability"], results[1]["result"]["positive_probability"]
            comparison = {
                "probability_diff": round(abs(p0 - p1), 5),
                "same_prediction": results[0]["result"]["predicted_class"] == results[1]["result"]["predicted_class"],
            }
        return {
            "task": task,
            "title": TASK_NAMES[task],
            "status": status,
            "reason": reason,
            "algorithms": algorithms,
            "requested_user_ids": requested_user_ids,
            "results": results,
            "plot_urls": plot_urls,
            "comparison": comparison,
            "evaluation": report.get(task),
            "versions": {
                "data_version": clean_state["data_version"],
                "model_version": report["model_version"],
                "rule_version": clean_state["rule_version"],
                "metric_version": clean_state["metric_version"],
                "split": clean_state["split"],
            },
            "limitations": report.get("limitations") or [],
        }

    # Graph tasks
    tools = graph_tools.tools_ready()
    eval_report = graph_tools.active_evaluation(tools)
    settings = eval_report["selected"] if eval_report else graph_tools.DEFAULTS

    results = []
    for alg in algorithms:
        try:
            if task == "recommend":
                uid = params.get("user_id")
                if not isinstance(uid, int) or uid <= 0:
                    raise ServiceUnavailable("INVALID_PARAMETER", "电影推荐需要有效的正整数 UserID")
                exclude = list(params.get("exclude_genres") or [])
                unknown = set(exclude).difference(tools.graph["genre_names"])
                if unknown:
                    raise ServiceUnavailable("INVALID_PARAMETER", "未知排除类型：" + "、".join(sorted(unknown)))
                opts = {
                    "user_id": uid,
                    "count": int(params.get("count") or 10),
                    "exclude_genres": exclude,
                    "neighbors": int(params.get("neighbors") or settings["neighbors"]),
                }
            elif task == "community":
                opts = {
                    "movie_id": params.get("movie_id"),
                    "community_id": params.get("community_id"),
                    "groups": int(params.get("communities") or settings["communities"]),
                }
            else:
                opts = {
                    "count": int(params.get("count") or 10),
                    "movie_id": params.get("movie_id"),
                    "user_id": params.get("user_id"),
                    "genre": params.get("genre"),
                    "steps": int(params.get("steps") or settings["steps"]),
                    "damping": float(params.get("damping") or settings["damping"]),
                }
            item = tools.run(task, alg, **opts)
            item["evaluation"] = eval_report["test"][task][alg] if eval_report else None
            results.append(item)
        except ServiceUnavailable as err:
            results.append({"algorithm": alg, "status": err.status, "reason": str(err)})

    succeeded = sum(item.get("status") == "SUCCESS" for item in results)
    status = "SUCCESS" if succeeded == len(results) else "PARTIAL" if succeeded else results[0].get("status", "FAILED")
    reason = None if status == "SUCCESS" else next((i.get("reason") for i in results if i.get("status") != "SUCCESS"), "图谱任务未全部成功")
    comparison = None
    if task in {"recommend", "link"} and succeeded == 2:
        set0 = {m["movie_id"] for m in results[0].get("movies") or []}
        set1 = {m["movie_id"] for m in results[1].get("movies") or []}
        comparison = {"top_k_overlap": len(set0.intersection(set1)), "overlap_movie_ids": sorted(set0.intersection(set1))}
    elif task == "community" and succeeded == 2:
        m0, m1 = results[0]["metrics"]["modularity"], results[1]["metrics"]["modularity"]
        comparison = {"modularity_diff": round(m0 - m1, 5), "higher_modularity": results[0]["algorithm"] if m0 >= m1 else results[1]["algorithm"]}

    seed_info = None
    if task == "link":
        if params.get("movie_id"):
            pos = tools.movie_index.get(params["movie_id"])
            seed_info = {"kind": "movie", "id": params["movie_id"], "label": tools.title[pos] if pos is not None else f"电影 #{params['movie_id']}"}
        elif params.get("user_id"):
            seed_info = {"kind": "user", "id": params["user_id"], "label": f"用户 #{params['user_id']} 的训练期高分电影"}
        elif params.get("genre"):
            seed_info = {"kind": "genre", "id": params["genre"], "label": f"{GENRE_ZH.get(params['genre'], params['genre'])}类型电影"}
        else:
            seed_info = {"kind": "global", "id": "all", "label": "全图均匀种子（全局结构重要性）"}

    limitations = list(tools.report.get("limitations") or [])
    if task == "link":
        limitations.append("链接分析分数仅表示电影投影图上的游走访问概率，不等同于电影质量或用户个人喜好。")
    elif task == "community":
        limitations.append("电影社区来自投影图上的无监督聚类，无人工真值标签，模块度衡量图内聚结构。")
    elif task == "recommend":
        limitations.append("推荐基于训练期评分与类型关系，已排除用户训练期已看电影。")

    return {
        "task": task,
        "title": TASK_NAMES[task],
        "status": status,
        "reason": reason,
        "algorithms": algorithms,
        "seed": seed_info,
        "results": results,
        "comparison": comparison,
        "evaluation_status": "SUCCESS" if eval_report else "NOT_COMPLETED",
        "evaluation": eval_report["test"][task] if eval_report else None,
        "versions": {
            "data_version": tools.report["data_version"],
            "model_version": tools.report["model_version"],
            "graph_version": tools.report["graph_version"],
            "algorithm_version": graph_tools.ALGORITHM_VERSION,
            "rule_version": tools.report["rule_version"],
            "metric_version": tools.report["metric_version"],
            "split": tools.report["split"],
        },
        "limitations": limitations,
    }


def deterministic_summary(tasks_out: list[dict[str, Any]]) -> str:
    lines = []
    for block in tasks_out:
        task = block["task"]
        if block["status"] not in {"SUCCESS", "PARTIAL"}:
            lines.append(f"{block['title']}未完成（{block['status']}）：{block.get('reason') or '请检查输入或前置状态'}。")
            continue
        if task == "cleaning":
            comp = block["cleaning"]["dataset_composite"]
            rc = block["cleaning"]["row_change"]
            lines.append(
                f"已完成数据清洗与五维质量评估核验：数据集综合分由清洗前的 {comp['raw']} 提升至 {comp['clean']}；"
                f"有效评分保留 {rc['ratings']['clean']:,} 条（原始 {rc['ratings']['raw']:,} 条，移除或隔离 {rc['ratings']['removed']:,} 条），"
                f"有效用户 {rc['users']['clean']:,} 位，有效电影 {rc['movies']['clean']:,} 部。"
            )
        elif task == "classification":
            parts = []
            for item in block["results"]:
                if item.get("status") == "SUCCESS":
                    prob = item["result"]["positive_probability"]
                    label = "高分（≥4分）" if item["result"]["predicted_class"] == 1 else "低分（<4分）"
                    parts.append(f"{ALG_NAMES.get(item['algorithm'], item['algorithm'])}预测为{label}（高分概率 {prob:.1%}）")
            first = block["results"][0]
            movie_label = first.get("movie_title") or f"电影 #{first.get('movie_id')}"
            lines.append(f"针对用户 #{first.get('user_id')} 与「{movie_label}」：{'；'.join(parts)}。预测以发生评分为前提。")
        elif task == "clustering":
            parts = []
            for item in block["results"]:
                if item.get("status") == "SUCCESS":
                    r = item["result"]
                    parts.append(f"用户 #{item['user_id']}（{ALG_NAMES.get(item['algorithm'], item['algorithm'])}）：{r.get('display_name') or r.get('summary')}")
                else:
                    parts.append(f"用户 #{item.get('user_id', '')}（{ALG_NAMES.get(item.get('algorithm', ''), '')}）：{item.get('reason')}")
            lines.append("用户训练期偏好分群结果：" + "；".join(parts[:6]) + "。")
        elif task == "reduction":
            parts = []
            for item in block["results"]:
                if item.get("status") == "SUCCESS":
                    r = item["result"]
                    parts.append(
                        f"{ALG_NAMES.get(item['algorithm'], item['algorithm'])}（{r['original_dimensions']}→{r['reduced_dimensions']}维，"
                        f"解释方差 {r['explained_variance']:.4f}，重构误差 {r['reconstruction_rmse']:.4f}，"
                        f"聚类一致 ARI {r['clustering_comparison']['ari']:.4f}）"
                    )
            lines.append("用户画像降维与聚类对照：" + "；".join(parts) + "。右侧画布已加载二维散点图。")
        elif task == "recommend":
            parts = []
            for item in block["results"]:
                if item.get("status") == "SUCCESS" and item.get("movies"):
                    top1 = item["movies"][0]
                    parts.append(f"{ALG_NAMES.get(item['algorithm'], item['algorithm'])}返回 {len(item['movies'])} 部，首位为「{top1['title']}」")
            overlap = (block.get("comparison") or {}).get("top_k_overlap")
            tail = f"两种算法 Top-K 重合 {overlap} 部。" if overlap is not None else ""
            lines.append("电影推荐已基于已校验知识图谱生成：" + "；".join(parts) + "。" + tail + "每部电影均附带可核验的图谱证据。")
        elif task == "community":
            parts = []
            for item in block["results"]:
                if item.get("status") == "SUCCESS":
                    m = item["metrics"]
                    parts.append(f"{ALG_NAMES.get(item['algorithm'], item['algorithm'])}划分为 {m['community_count']} 个社区（模块度 {m['modularity']:.4f}，已聚焦社区 {item['selected_community']}）")
            lines.append("电影社区发现完成：" + "；".join(parts) + "。右侧画布展示社区摘要与代表性子图。")
        elif task == "link":
            parts = []
            for item in block["results"]:
                if item.get("status") == "SUCCESS" and item.get("movies"):
                    top1 = item["movies"][0]
                    parts.append(f"{ALG_NAMES.get(item['algorithm'], item['algorithm'])}首位为「{top1['title']}」（访问概率 {top1['score']:.5f}）")
            overlap = (block.get("comparison") or {}).get("top_k_overlap")
            tail = f"两种算法前序重合 {overlap} 部。" if overlap is not None else ""
            lines.append("链接分析完成：" + "；".join(parts) + "。" + tail + "注意：分数仅反映图结构上的访问概率，不代表电影质量或用户喜好。")
    return "\n".join(lines)


def _compact_evidence(tasks_out: list[dict[str, Any]]) -> list[dict[str, Any]]:
    compact = []
    for block in tasks_out:
        entry: dict[str, Any] = {
            "task": block["task"],
            "title": block["title"],
            "status": block["status"],
            "reason": block.get("reason"),
            "algorithms": block.get("algorithms"),
            "comparison": block.get("comparison"),
            "versions": block.get("versions"),
            "limitations": block.get("limitations"),
        }
        if block["task"] == "cleaning":
            c = block["cleaning"]
            entry["dataset_composite"] = c["dataset_composite"]
            entry["scores"] = c["scores"]
            entry["row_change"] = c["row_change"]
            entry["disposition_actions"] = {t: v["by_action"] for t, v in c["disposition"].items()}
        else:
            trimmed = []
            for res in (block.get("results") or [])[:6]:
                r = {k: v for k, v in res.items() if k not in {"movies", "communities", "subgraph"}}
                if res.get("movies"):
                    r["top_movies"] = [
                        {
                            "rank": i + 1,
                            "movie_id": m["movie_id"],
                            "title": m["title"],
                            "genres": m.get("genres"),
                            "score": round(float(m["score"]), 6),
                            "evidence_sample": (m.get("evidence") or [])[:1],
                        }
                        for i, m in enumerate(res["movies"][:5])
                    ]
                    r["returned_count"] = len(res["movies"])
                if res.get("communities"):
                    r["selected_community"] = res.get("selected_community")
                    r["communities_summary"] = [
                        {
                            "community_id": g["community_id"],
                            "movie_count": g["movie_count"],
                            "internal_edges": g["internal_edges"],
                            "representatives": [m["title"] for m in g["representatives"]],
                        }
                        for g in res["communities"][:8]
                    ]
                trimmed.append(r)
            entry["results"] = trimmed
        compact.append(entry)
    return compact


def _extract_entities(tasks_out: list[dict[str, Any]], payload: dict[str, Any]) -> dict[str, Any]:
    ctx: dict[str, Any] = {}
    if payload.get("user_id"):
        ctx["last_user_id"] = payload["user_id"]
    elif payload.get("user_ids"):
        ctx["last_user_id"] = payload["user_ids"][0]
    if payload.get("movie_id"):
        ctx["last_movie_id"] = payload["movie_id"]
    if payload.get("genre"):
        ctx["last_genre"] = payload["genre"]
    for block in tasks_out:
        for res in block.get("results") or []:
            if not ctx.get("last_user_id") and res.get("user_id"):
                ctx["last_user_id"] = res["user_id"]
            if not ctx.get("last_movie_id") and res.get("movie_id"):
                ctx["last_movie_id"] = res["movie_id"]
            if not ctx.get("last_movie_id") and res.get("movies"):
                ctx["last_movie_id"] = res["movies"][0]["movie_id"]
    return ctx


def execute_run(payload: dict[str, Any], *, explicit_overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    run_id = uuid.uuid4().hex
    started = time.perf_counter()
    planned_tasks: list[tuple[str, list[str], dict[str, Any]]] = []
    mode: Literal["natural", "structured"] = "structured"
    plan_meta: dict[str, Any] = {}

    if payload.get("task") is not None:
        task_name = payload["task"]
        algs = select_algorithms(task_name, payload.get("question"), payload.get("algorithm"))
        planned_tasks.append((task_name, algs, payload))
    else:
        question = (payload.get("question") or "").strip()
        if not question:
            raise ServiceUnavailable("INVALID_PARAMETER", "请输入自然语言问题，或展开工具参数面板直接发起分析")
        mode = "natural"
        planned = llm.plan(question, context=payload.get("context"))
        plan_meta = {"agent_model": planned.get("model"), "plan_request_id": planned.get("request_id")}
        if not planned["calls"]:
            raise ServiceUnavailable("INVALID_PARAMETER", planned["reason"])

        grouped: dict[str, dict[str, dict[str, Any]]] = {}
        order: list[str] = []
        for call in planned["calls"]:
            task_name, alg_name = llm.TOOL_TASK_MAP[call["name"]]
            if task_name not in grouped:
                grouped[task_name] = {}
                order.append(task_name)
            grouped[task_name][alg_name] = call["arguments"]

        overrides = explicit_overrides or {}
        for task_name in order:
            expected_algs = select_algorithms(task_name, question, None)
            merged: dict[str, Any] = {}
            for alg_args in grouped[task_name].values():
                merged.update({k: v for k, v in alg_args.items() if v is not None})
            merged.update(overrides)
            planned_tasks.append((task_name, expected_algs, merged))

    tasks_out = [_execute_task(task_name, algs, params, run_id=run_id) for task_name, algs, params in planned_tasks]

    succeeded = sum(item["status"] == "SUCCESS" for item in tasks_out)
    partial = any(item["status"] == "PARTIAL" for item in tasks_out)
    overall_status = "SUCCESS" if succeeded == len(tasks_out) else "PARTIAL" if (succeeded > 0 or partial) else tasks_out[0]["status"]
    overall_reason = None if overall_status == "SUCCESS" else next((i.get("reason") for i in tasks_out if i["status"] != "SUCCESS"), "部分任务未完成")

    if mode == "natural" and overall_status in {"SUCCESS", "PARTIAL"}:
        explained = llm.explain(payload.get("question") or "", {"tasks": _compact_evidence(tasks_out)}, followup=False)
        answer = explained["answer"]
        plan_meta["explain_request_id"] = explained.get("request_id")
        plan_meta["agent_model"] = explained.get("model")
    else:
        answer = deterministic_summary(tasks_out)

    versions: dict[str, Any] = {}
    for block in tasks_out:
        for k, v in (block.get("versions") or {}).items():
            if v is not None and k not in versions:
                versions[k] = v

    record = {
        "run_id": run_id,
        "status": overall_status,
        "reason": overall_reason,
        "mode": mode,
        "question": payload.get("question"),
        "answer": answer,
        "tasks": tasks_out,
        "versions": versions,
        "context_entities": _extract_entities(tasks_out, payload),
        "elapsed_seconds": round(time.perf_counter() - started, 4),
        **plan_meta,
    }
    runs_dir().mkdir(parents=True, exist_ok=True)
    write_json(runs_dir() / f"{run_id}.json", record)
    return record


def list_runs(limit: int = 30) -> list[dict[str, Any]]:
    directory = runs_dir()
    if not directory.is_dir():
        return []
    files = sorted(directory.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    items: list[dict[str, Any]] = []
    for path in files[:limit]:
        try:
            rec = read_json(path)
        except (OSError, ValueError):
            continue
        tasks = rec.get("tasks") or []
        items.append({
            "run_id": rec.get("run_id") or path.stem,
            "status": rec.get("status"),
            "mode": rec.get("mode"),
            "question": rec.get("question"),
            "title": tasks[0].get("title") if tasks else "分析任务",
            "tasks": [t.get("task") for t in tasks if t.get("task")],
            "answer": (rec.get("answer") or "")[:140],
            "elapsed_seconds": rec.get("elapsed_seconds"),
            "updated_at": int(path.stat().st_mtime * 1000),
        })
    return items


def read_run(run_id: str) -> dict[str, Any]:
    if not re.fullmatch(r"[0-9a-f]{32}", run_id):
        raise ServiceUnavailable("UNKNOWN_ID", "分析记录不存在")
    path = runs_dir() / f"{run_id}.json"
    if not path.is_file():
        raise ServiceUnavailable("UNKNOWN_ID", "分析记录不存在")
    return read_json(path)


def check_version_freshness(record: dict[str, Any]) -> None:
    clean = cleaning.inspect_cleaning()
    ana = analytics.inspect_analytics(clean)
    gr = graph_tools.inspect_graph()
    current = {
        "data_version": clean.get("data_version") if clean["status"] == "READY" else None,
        "model_version": ana.get("model_version") if ana["status"] == "READY" else None,
        "graph_version": gr.get("graph_version") if gr["status"] == "READY" else None,
    }
    recorded = record.get("versions") or {}
    for key, label in (("data_version", "清洗数据版本"), ("model_version", "用户模型版本"), ("graph_version", "知识图谱版本")):
        if recorded.get(key) and current.get(key) != recorded.get(key):
            raise ServiceUnavailable("VERSION_MISMATCH", f"本次记录使用的{label}与当前系统版本不一致，请重新查询")


def followup_run(run_id: str, question: str) -> dict[str, Any]:
    record = read_run(run_id)
    check_version_freshness(record)
    if record.get("status") not in {"SUCCESS", "PARTIAL"}:
        raise ServiceUnavailable("NOT_COMPLETED", "该次分析未产生可用于追问的已登记结果")
    reply = llm.explain(
        question,
        {"original_question": record.get("question"), "versions": record.get("versions"), "tasks": _compact_evidence(record.get("tasks") or [])},
        followup=True,
    )
    return {
        "status": "SUCCESS",
        "run_id": run_id,
        "answer": reply["answer"],
        "agent_model": reply.get("model"),
        "versions": record.get("versions"),
        "hypotheses_verified": False,
    }


def inspect_entity(kind: Literal["user", "movie", "genre"], identifier: str) -> dict[str, Any]:
    tools = graph_tools.tools_ready()
    if kind == "genre":
        if identifier not in tools.graph["genre_names"]:
            raise ServiceUnavailable("UNKNOWN_ID", f"未知电影类型：{identifier}")
        pos = tools.graph["genre_names"].index(identifier)
        all_pos = tools.graph["genres"][:, [pos]].nonzero()[0]
        return {
            "status": "SUCCESS",
            "kind": "genre",
            "genre": identifier,
            "genre_zh": GENRE_ZH.get(identifier, identifier),
            "movie_count": int(len(all_pos)),
            "movies": [tools.movie(i) for i in all_pos[:12]],
            "provenance": tools.source("IN_GENRE"),
        }

    if not re.fullmatch(r"[1-9][0-9]*", identifier):
        raise ServiceUnavailable("INVALID_PARAMETER", "实体 ID 须为正整数")
    num_id = int(identifier)
    position = tools.position(kind, num_id)

    if kind == "movie":
        row = tools.graph["projection"][position]
        neighbors = sorted(zip(row.indices, row.data), key=lambda item: (-item[1], item[0]))[:10]
        r_col = tools.graph["ratings"][:, position]
        rating_count = int(r_col.nnz)
        rating_mean = round(float(r_col.data.mean()), 3) if rating_count else None
        eval_report = graph_tools.active_evaluation(tools)
        groups = eval_report["selected"]["communities"] if eval_report else graph_tools.DEFAULTS["communities"]
        labels, _ = tools.partition("kmeans", groups)
        return {
            "status": "SUCCESS",
            "kind": "movie",
            **tools.movie(position),
            "training_stats": {"rating_count": rating_count, "mean_rating": rating_mean},
            "default_community_id": int(labels[position]),
            "default_community_groups": groups,
            "related": [{**tools.movie(i), "weight": round(float(w), 4)} for i, w in neighbors],
            "provenance": tools.source("Movie"),
            "projection_provenance": tools.source("MOVIE_SIMILARITY"),
        }

    history = tools.graph["r_edges"].loc[tools.graph["r_edges"].user_id == num_id].nlargest(10, "timestamp")
    recorded = [
        {"movie": tools.movie(tools.movie_index[row.movie_id]), "rating": int(row.rating), "timestamp": int(row.timestamp)}
        for row in history.itertuples()
    ]
    raw_attr = tools.graph["users"].iloc[position].to_dict()
    age_val, occ_val = raw_attr.get("age"), raw_attr.get("occupation")
    age_int = int(age_val) if age_val == age_val and str(age_val).isdigit() else None
    occ_int = int(occ_val) if occ_val == occ_val and str(occ_val).isdigit() else None
    attributes = {
        "gender": "女" if raw_attr.get("gender") == "F" else "男" if raw_attr.get("gender") == "M" else "未填",
        "age": AGE_LABELS.get(age_int, "未填"),
        "occupation": OCCUPATION_LABELS.get(occ_int, "未填"),
        "zip": str(raw_attr.get("zip")) if raw_attr.get("zip") == raw_attr.get("zip") else "未填",
        "notice": "人口属性由用户自愿填写且未经独立核验",
    }
    derived = tools.graph["derived"]
    profile_index = derived["ids"].tolist().index(num_id)
    profile_vec = derived["profiles"][profile_index]
    top_genres = [
        {"genre": GENRES[idx], "label": GENRE_ZH.get(GENRES[idx], GENRES[idx]), "score": round(float(profile_vec[idx]), 4)}
        for idx in np.argsort(profile_vec[: len(GENRES)])[-5:][::-1]
        if float(profile_vec[idx]) > 0
    ]
    group_index = next((i for i, name in enumerate(derived["eligible_ids"]) if name == num_id), None)
    groups, coordinates = {}, {}
    if group_index is not None:
        analytics_report = read_json(analytics_dir() / "report.json")
        for alg_key, values in derived["labels"].items():
            cid = int(values[group_index])
            summ = (analytics_report.get("clustering", {}).get(alg_key, {}).get("summaries", {}) or {}).get(str(cid))
            groups[alg_key] = {
                "cluster_id": cid,
                "is_noise": cid == -1,
                "summary": summ["summary"] if summ else ("离群用户（未归入稳定群体）" if cid == -1 else f"群体 {cid}"),
            }
        coordinates = {key: [round(float(v), 4) for v in values[group_index].tolist()] for key, values in derived["coordinates"].items()}
    r_row = tools.graph["ratings"][position]
    return {
        "status": "SUCCESS",
        "kind": "user",
        "user_id": num_id,
        "attributes": attributes,
        "training_stats": {
            "rating_count": int(r_row.nnz),
            "mean_rating": round(float(r_row.data.mean()), 3) if r_row.nnz else None,
            "eligible_for_clustering": group_index is not None,
        },
        "top_genres": top_genres,
        "groups": groups,
        "coordinates": coordinates,
        "recent_ratings": recorded,
        "model_version": tools.report["model_version"],
        "provenance": tools.source("User"),
        "rating_provenance": tools.source("RATED"),
    }


def render_html_report(record: dict[str, Any]) -> str:
    def cell(val: Any) -> str:
        return escape(str(val if val is not None else "-"))

    def table(headers: list[str], rows: list[list[Any]]) -> str:
        head = "".join(f"<th>{cell(h)}</th>" for h in headers)
        body = "".join("<tr>" + "".join(f"<td>{cell(c)}</td>" for c in row) + "</tr>" for row in rows)
        return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"

    versions = record.get("versions") or {}
    meta_rows = [
        ["记录标识", record.get("run_id")],
        ["输入问题", record.get("question") or "结构化工具调用"],
        ["执行模式", "自然语言调度" if record.get("mode") == "natural" else "结构化工具直调"],
        ["执行状态", record.get("status")],
        ["清洗数据版本", versions.get("data_version") or "-"],
        ["用户模型版本", versions.get("model_version") or "-"],
        ["知识图谱版本", versions.get("graph_version") or "-"],
    ]
    sections = []
    for block in record.get("tasks") or []:
        rows = []
        for item in block.get("results") or []:
            alg = ALG_NAMES.get(item.get("algorithm"), item.get("algorithm", "-"))
            st = item.get("status", "-")
            if block["task"] == "cleaning":
                comp = item.get("dataset_composite") or {}
                detail = f"综合分 {comp.get('raw')} -> {comp.get('clean')}，共 {item.get('job_count')} 个 Hadoop 作业"
            elif block["task"] == "classification" and st == "SUCCESS":
                detail = f"用户 #{item['user_id']} / 电影 #{item['movie_id']}，高分概率 {item['result']['positive_probability']:.2%}"
            elif block["task"] == "clustering" and st == "SUCCESS":
                detail = f"用户 #{item['user_id']}，{item['result'].get('display_name') or item['result'].get('summary')}"
            elif block["task"] == "reduction" and st == "SUCCESS":
                r = item["result"]
                detail = f"{r['original_dimensions']} -> {r['reduced_dimensions']} 维，解释方差 {r['explained_variance']}，RMSE {r['reconstruction_rmse']}"
            elif block["task"] in {"recommend", "link"} and st == "SUCCESS":
                top3 = "、".join(m["title"] for m in (item.get("movies") or [])[:3])
                detail = f"返回 {len(item.get('movies') or [])} 部；前列：{top3}"
            elif block["task"] == "community" and st == "SUCCESS":
                m = item["metrics"]
                detail = f"{m['community_count']} 个社区，模块度 {m['modularity']:.4f}，聚焦社区 {item.get('selected_community')}"
            else:
                detail = item.get("reason") or "-"
            rows.append([alg, st, detail])
        lims = "".join(f"<li>{cell(x)}</li>" for x in (block.get("limitations") or []))
        sections.append(f"<h2>{cell(block.get('title'))}</h2>" + table(["算法 / 工具", "状态", "结果摘要"], rows) + (f"<ul>{lims}</ul>" if lims else ""))

    answer_html = f"<h2>分析结论</h2><p>{escape(record.get('answer') or '')}</p>" if record.get("answer") else ""
    return (
        "<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'><title>MovieLens 智能分析报告</title>"
        "<style>body{font:15px/1.65 'PingFang SC','Microsoft YaHei',system-ui,sans-serif;color:#162033;background:#f3f5f8;margin:0}"
        "main{max-width:920px;margin:28px auto;padding:32px 40px;background:#fff;border:1px solid #e2e7ef}"
        "h1{font-size:24px;margin:0 0 8px}h2{font-size:17px;margin:26px 0 10px;padding-left:10px;border-left:3px solid #2558d4}"
        "p{white-space:pre-wrap;color:#334155}table{width:100%;border-collapse:collapse;font-size:14px;margin:8px 0 16px}"
        "th,td{border:1px solid #e2e7ef;padding:8px 10px;text-align:left}th{background:#f8fafc}"
        "ul{padding-left:20px;color:#526075;font-size:13px}@media print{body{background:#fff}main{border:0;margin:0;padding:0}}</style>"
        "</head><body><main><h1>MovieLens 智能分析报告</h1>"
        + table(["项目", "内容"], meta_rows)
        + answer_html
        + "".join(sections)
        + "</main></body></html>"
    )
