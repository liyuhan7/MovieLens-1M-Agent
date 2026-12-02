"""Validation-period parameter selection and held-out test evaluation for all 6 graph tools."""
from __future__ import annotations

import itertools
import json
import time
from collections import defaultdict

import numpy as np
import pandas as pd

from movielens_agent.config import T1, T2, cleaning_dir
from movielens_agent.graph import eval_report_file, load_raw_graph
from movielens_agent.graph_tools import ALGORITHM_VERSION, GRAPH_ALGORITHMS, GraphTools
from movielens_agent.provenance import read_json, sha256, write_json


def _recommendation_relevance(tools: GraphTools, table: pd.DataFrame):
    eligible = defaultdict(set)
    positives = table.loc[table.rating >= 4, ["user_id", "movie_id"]]
    for user_id, group in positives.groupby("user_id"):
        user = tools.user_index.get(user_id)
        if user is None or not tools.graph["positive"][user].nnz:
            continue
        seen = set(tools.graph["ratings"][user].indices)
        eligible[user].update(
            pos for movie in group.movie_id if (pos := tools.movie_index.get(movie)) is not None and pos not in seen
        )
    return {user: targets for user, targets in eligible.items() if targets}, len(positives)


def _recommendation_metrics(tools: GraphTools, relevance, algorithm: str, neighbors: int, count: int):
    start = time.perf_counter()
    discounts = 1 / np.log2(np.arange(count) + 2)
    hits, gains, shown = [], [], set()
    for user, target in relevance.items():
        scores = tools.recommendation_scores(user, algorithm, neighbors)
        scores[tools.graph["ratings"][user].indices] = -np.inf
        ranking = [pos for pos in tools.ordered(scores, count) if scores[pos] > 0]
        shown.update(ranking)
        matching = [i for i, pos in enumerate(ranking) if pos in target]
        hits.append(len(matching) / len(target))
        gains.append(discounts[matching].sum() / discounts[: min(count, len(target))].sum())
    return {
        "recall_at_k": float(np.mean(hits)) if hits else None,
        "ndcg_at_k": float(np.mean(gains)) if gains else None,
        "coverage": len(shown) / len(tools.movie_ids),
        "elapsed_seconds": time.perf_counter() - start,
        "evaluated_users": len(relevance),
    }


def _co_rated_pairs(tools: GraphTools, table: pd.DataFrame):
    rng = np.random.default_rng(42)
    pairs = set()
    relevant = table.loc[table.rating >= 4, ["user_id", "movie_id"]]
    for user_id, group in relevant.groupby("user_id"):
        if user_id not in tools.user_index:
            continue
        movies = sorted(set(group.movie_id).intersection(tools.movie_index))
        if len(movies) > 10:
            movies = sorted(rng.choice(movies, size=10, replace=False))
        pairs.update((a, b) for a, b in itertools.combinations(movies, 2))
    return sorted(pairs)


def _community_metrics(tools: GraphTools, pairs, algorithm: str, groups: int):
    labels, metrics = tools.partition(algorithm, groups)
    sizes = np.unique(labels, return_counts=True)[1]
    n = len(labels)
    baseline = float(np.sum(sizes * (sizes - 1)) / (n * (n - 1)))
    agreement = (sum(labels[tools.movie_index[a]] == labels[tools.movie_index[b]] for a, b in pairs) / len(pairs)) if pairs else None
    return {
        **metrics,
        "held_out_pair_count": len(pairs),
        "held_out_same_community": agreement,
        "same_community_by_size": baseline,
        "held_out_agreement_above_baseline": float(agreement - baseline) if pairs else None,
    }


def _probe_pairs(pairs, seed_limit: int = 28):
    neighbors = defaultdict(set)
    for a, b in pairs:
        neighbors[a].add(b)
        neighbors[b].add(a)
    selected = sorted(neighbors, key=lambda node: (-len(neighbors[node]), node))[:seed_limit]
    return {node: neighbors[node] for node in selected}


def _link_metrics(tools: GraphTools, probes, algorithm: str, *, count: int, **parameters):
    started = time.perf_counter()
    hits = []
    for movie_id, targets in probes.items():
        ranking = tools.link(algorithm, count=count, movie_id=movie_id, **parameters)["movies"]
        hits.append(sum(row["movie_id"] in targets for row in ranking) / len(targets))
    return {
        "held_out_colike_recall_at_k": float(np.mean(hits)) if hits else None,
        "probe_movies": len(hits),
        "elapsed_seconds": time.perf_counter() - started,
    }


def evaluate(count: int = 10) -> dict:
    graph = load_raw_graph()
    tools = GraphTools(graph)
    src = cleaning_dir()
    report = read_json(src / "report.json")
    ratings_path = src / "ratings.dat"
    if report["output_data_version"] != tools.report["data_version"] or sha256(ratings_path) != tools.report["table_sha256"]["ratings"]:
        raise RuntimeError("评价数据与当前图谱版本不匹配")

    ratings = pd.read_csv(ratings_path, sep="::", engine="python", encoding="utf-8", names=["user_id", "movie_id", "rating", "timestamp"])
    validation = ratings.loc[(ratings.timestamp > T1) & (ratings.timestamp <= T2)]
    val_rel, val_pos = _recommendation_relevance(tools, validation)
    val_pairs = _co_rated_pairs(tools, validation)
    val_probes = _probe_pairs(val_pairs)
    if not val_rel or not val_pairs:
        raise RuntimeError("验证期缺少可用于参数选择的数据")

    neighbors = {v: _recommendation_metrics(tools, val_rel, "item_item", v, count) for v in (20, 40, 60)}
    best_neighbors = max(neighbors, key=lambda v: neighbors[v]["ndcg_at_k"])

    group_results = {g: {alg: _community_metrics(tools, val_pairs, alg, g) for alg in GRAPH_ALGORITHMS["community"]} for g in (6, 8, 10)}
    best_groups = max(group_results, key=lambda g: sum(m["held_out_agreement_above_baseline"] for m in group_results[g].values()))

    damping = {v: _link_metrics(tools, val_probes, "pagerank", count=count, damping=v) for v in (0.7, 0.85, 0.95)}
    steps = {v: _link_metrics(tools, val_probes, "random_walk", count=count, steps=v) for v in (2, 4, 8)}
    best_damping = max(damping, key=lambda v: damping[v]["held_out_colike_recall_at_k"])
    best_steps = max(steps, key=lambda v: steps[v]["held_out_colike_recall_at_k"])

    test = ratings.loc[ratings.timestamp > T2]
    test_rel, test_pos = _recommendation_relevance(tools, test)
    test_pairs = _co_rated_pairs(tools, test)
    test_probes = _probe_pairs(test_pairs)
    link_params = {"pagerank": {"damping": best_damping}, "random_walk": {"steps": best_steps}}
    global_link = {alg: tools.link(alg, count=count, **p) for alg, p in link_params.items()}
    global_sets = [{row["movie_id"] for row in res["movies"]} for res in global_link.values()]

    final = {
        "status": "SUCCESS",
        "graph_version": tools.report["graph_version"],
        "data_version": tools.report["data_version"],
        "split": tools.report["split"],
        "k": count,
        "algorithm_version": ALGORITHM_VERSION,
        "selected": {"neighbors": best_neighbors, "communities": best_groups, "damping": best_damping, "steps": best_steps},
        "validation": {
            "eligible_recommendation_users": len(val_rel),
            "positive_ratings": val_pos,
            "item_neighbors": neighbors,
            "community_count": group_results,
            "pagerank_damping": damping,
            "walk_steps": steps,
        },
        "test": {
            "eligible_recommendation_users": len(test_rel),
            "positive_ratings": test_pos,
            "recommend": {alg: _recommendation_metrics(tools, test_rel, alg, best_neighbors, count) for alg in GRAPH_ALGORITHMS["recommend"]},
            "community": {alg: _community_metrics(tools, test_pairs, alg, best_groups) for alg in GRAPH_ALGORITHMS["community"]},
            "link": {alg: _link_metrics(tools, test_probes, alg, count=count, **p) for alg, p in link_params.items()},
        },
        "global_link_comparison": {
            "top_k_overlap": len(global_sets[0].intersection(global_sets[1])),
            "scores": global_link,
        },
        "protocol": [
            "推荐以未在训练期评分、已在图谱中且评价期评分至少 4 分的电影为相关项，各算法共享候选与分母。",
            "社区代理指标使用评价期同一用户的共同高分电影对，并按社区规模扣除随机基线。",
            "链接分析将评价期共同高分电影对作为排序代理指标，按共同高分邻居数选至多 28 个探针。",
            "评价期数据仅用于参数选择与一次性测试评价，从未写入知识图谱。",
        ],
    }
    write_json(eval_report_file(), final)
    return final


def main() -> None:
    result = evaluate()
    print(json.dumps({"graph_version": result["graph_version"], "selected": result["selected"], "test": result["test"]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
