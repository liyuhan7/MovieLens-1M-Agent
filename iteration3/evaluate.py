"""Select on validation data and evaluate the locked configuration on held-out data."""
import argparse
import itertools
import json
import time
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

from iteration2.train import T1, T2
from iteration3.algorithms import ALGORITHM_VERSION, ALGORITHMS, GraphTools
from iteration3.graph import DEFAULT_UPSTREAM, EVAL_REPORT, load_graph, read_json, sha256, write_json


def recommendation_relevance(tools, table):
    eligible = defaultdict(set)
    positives = table.loc[table.rating >= 4, ["user_id", "movie_id"]]
    for user_id, group in positives.groupby("user_id"):
        user = tools.user_index.get(user_id)
        if user is None or not tools.graph["positive"][user].nnz:
            continue
        seen = set(tools.graph["ratings"][user].indices)
        eligible[user].update(pos for movie in group.movie_id
                              if (pos := tools.movie_index.get(movie)) is not None and pos not in seen)
    return {user: targets for user, targets in eligible.items() if targets}, len(positives)


def recommendation_metrics(tools, relevance, algorithm, neighbors, count):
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
        gains.append(discounts[matching].sum() / discounts[:min(count, len(target))].sum())
    return {"recall_at_k": float(np.mean(hits)) if hits else None,
            "ndcg_at_k": float(np.mean(gains)) if gains else None,
            "coverage": len(shown) / len(tools.movie_ids),
            "elapsed_seconds": time.perf_counter() - start, "evaluated_users": len(relevance)}


def co_rated_pairs(tools, table):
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


def community_metrics(tools, pairs, algorithm, groups):
    labels, metrics = tools.partition(algorithm, groups)
    sizes = np.unique(labels, return_counts=True)[1]
    n = len(labels)
    baseline = float(np.sum(sizes * (sizes - 1)) / (n * (n - 1)))
    agreement = (sum(labels[tools.movie_index[a]] == labels[tools.movie_index[b]]
                     for a, b in pairs) / len(pairs)) if pairs else None
    return {**metrics, "held_out_pair_count": len(pairs), "held_out_same_community": agreement,
            "same_community_by_size": baseline,
            "held_out_agreement_above_baseline": float(agreement - baseline) if pairs else None}


def probe_pairs(pairs, seed_limit=28):
    neighbors = defaultdict(set)
    for a, b in pairs:
        neighbors[a].add(b)
        neighbors[b].add(a)
    selected = sorted(neighbors, key=lambda node: (-len(neighbors[node]), node))[:seed_limit]
    return {node: neighbors[node] for node in selected}


def link_metrics(tools, probes, algorithm, *, count, **parameters):
    started = time.perf_counter()
    hits = []
    for movie_id, targets in probes.items():
        ranking = tools.link(algorithm, count=count, movie_id=movie_id, **parameters)["movies"]
        hits.append(sum(row["movie_id"] in targets for row in ranking) / len(targets))
    return {"held_out_colike_recall_at_k": float(np.mean(hits)) if hits else None,
            "probe_movies": len(hits), "elapsed_seconds": time.perf_counter() - started}


def evaluate(upstream=DEFAULT_UPSTREAM, count=10):
    graph = load_graph()
    tools = GraphTools(graph)
    source = upstream / "source"
    report = read_json(source / "iteration1-report.json")
    ratings_path = source / "ratings.dat"
    if (report["output_data_version"] != tools.report["data_version"] or
            sha256(ratings_path) != tools.report["table_sha256"]["ratings"]):
        raise RuntimeError("评价文件和图谱数据版本不匹配")
    ratings = pd.read_csv(ratings_path, sep="::", engine="python", encoding="utf-8",
                          names=["user_id", "movie_id", "rating", "timestamp"])
    validation = ratings.loc[(ratings.timestamp > T1) & (ratings.timestamp <= T2)]
    validation_relevance, validation_positive_count = recommendation_relevance(tools, validation)
    validation_pairs = co_rated_pairs(tools, validation)
    validation_probes = probe_pairs(validation_pairs)
    if not validation_relevance or not validation_pairs:
        raise RuntimeError("验证期缺少可用于参数选择的数据")
    neighbors = {value: recommendation_metrics(tools, validation_relevance, "item_item", value, count)
                 for value in (20, 40, 60)}
    best_neighbors = max(neighbors, key=lambda value: neighbors[value]["ndcg_at_k"])
    group_results = {groups: {algorithm: community_metrics(tools, validation_pairs, algorithm, groups)
                              for algorithm in ALGORITHMS["community"]} for groups in (6, 8, 10)}
    best_groups = max(group_results, key=lambda groups: sum(
        metrics["held_out_agreement_above_baseline"] for metrics in group_results[groups].values()))
    damping = {value: link_metrics(tools, validation_probes, "pagerank", count=count, damping=value)
               for value in (0.7, 0.85, 0.95)}
    steps = {value: link_metrics(tools, validation_probes, "random_walk", count=count, steps=value)
             for value in (2, 4, 8)}
    best_damping = max(damping, key=lambda value: damping[value]["held_out_colike_recall_at_k"])
    best_steps = max(steps, key=lambda value: steps[value]["held_out_colike_recall_at_k"])

    test = ratings.loc[ratings.timestamp > T2]
    test_relevance, test_positive_count = recommendation_relevance(tools, test)
    test_pairs = co_rated_pairs(tools, test)
    test_probes = probe_pairs(test_pairs)
    link_parameters = {"pagerank": {"damping": best_damping}, "random_walk": {"steps": best_steps}}
    global_link = {algorithm: tools.link(algorithm, count=count, **parameters)
                   for algorithm, parameters in link_parameters.items()}
    global_sets = [set(row["movie_id"] for row in result["movies"]) for result in global_link.values()]
    final = {
        "status": "SUCCESS", "graph_version": tools.report["graph_version"],
        "data_version": tools.report["data_version"], "split": tools.report["split"], "k": count,
        "algorithm_version": ALGORITHM_VERSION,
        "selected": {"neighbors": best_neighbors, "communities": best_groups,
                     "damping": best_damping, "steps": best_steps},
        "validation": {
            "eligible_recommendation_users": len(validation_relevance),
            "positive_ratings": validation_positive_count, "item_neighbors": neighbors,
            "community_count": group_results, "pagerank_damping": damping, "walk_steps": steps},
        "test": {
            "eligible_recommendation_users": len(test_relevance),
            "positive_ratings": test_positive_count,
            "recommend": {algorithm: recommendation_metrics(tools, test_relevance, algorithm, best_neighbors, count)
                          for algorithm in ALGORITHMS["recommend"]},
            "community": {algorithm: community_metrics(tools, test_pairs, algorithm, best_groups)
                          for algorithm in ALGORITHMS["community"]},
            "link": {algorithm: link_metrics(tools, test_probes, algorithm, count=count, **parameters)
                     for algorithm, parameters in link_parameters.items()},
        },
        "global_link_comparison": {
            "top_k_overlap": len(global_sets[0].intersection(global_sets[1])),
            "scores": global_link,
        },
        "protocol": [
            "推荐以未在训练期评分、已在图谱中、评价期评分至少 4 分的电影为相关项。",
            "没有训练期高分或没有可评价正例的用户不计入推荐均值。各算法共享候选与分母。",
            "社区代理指标使用评价期同一用户的共同高分电影对，并按社区大小扣除随机基线。",
            "链接分析将评价期共同高分电影对作为排序代理指标，按共同高分邻居数选至多 28 个探针。",
            "代理指标只用于选择与评价，评价期边从未写入图谱。社区与节点重要性没有人工真值。",
        ],
    }
    write_json(EVAL_REPORT, final)
    return final


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", type=Path, default=DEFAULT_UPSTREAM)
    args = parser.parse_args()
    result = evaluate(args.upstream)
    print(json.dumps({"graph_version": result["graph_version"], "selected": result["selected"],
                      "test": result["test"]}, ensure_ascii=False, indent=2))
