"""Six graph-backed tools operating on the single validated MovieLens knowledge graph."""
from __future__ import annotations

import time
from functools import lru_cache
from pathlib import Path

import networkx as nx
import numpy as np
from sklearn.cluster import AgglomerativeClustering, KMeans
from sklearn.decomposition import TruncatedSVD
from sklearn.preprocessing import normalize
from threadpoolctl import threadpool_limits

from movielens_agent.graph import eval_report_file, load_verified_graph, top_edges
from movielens_agent.provenance import ServiceUnavailable, read_json, sha256

GRAPH_ALGORITHMS = {
    "recommend": ("content", "item_item"),
    "community": ("kmeans", "agglomerative"),
    "link": ("pagerank", "random_walk"),
}
DEFAULTS = {"neighbors": 40, "communities": 6, "steps": 2, "damping": 0.95}
ALGORITHM_VERSION = sha256(Path(__file__))[:16]
PAGERANK_MAX_ITERATIONS = 1000
PAGERANK_TOLERANCE = 1e-9


class GraphTools:
    def __init__(self, graph: dict):
        self.graph = graph
        self.report = graph["report"]
        self.movie_ids = graph["movies_ids"]
        self.user_ids = graph["users_ids"]
        self.title = graph["movies"].title.tolist()
        self.user_index = {int(value): i for i, value in enumerate(self.user_ids)}
        self.movie_index = {int(value): i for i, value in enumerate(self.movie_ids)}
        self.movie_genres = graph["movie_genres"]

    def movie(self, position: int) -> dict:
        return {
            "movie_id": int(self.movie_ids[position]),
            "title": self.title[position],
            "genres": list(self.movie_genres[position]),
        }

    def position(self, kind: str, identifier: int) -> int:
        positions = self.user_index if kind == "user" else self.movie_index
        if identifier not in positions:
            raise ServiceUnavailable("UNKNOWN_ID", f"训练期图谱中没有该{'用户' if kind == 'user' else '电影'} ID")
        return positions[identifier]

    def ordered(self, scores, count: int):
        return np.lexsort((self.movie_ids, -np.asarray(scores)))[:count]

    def recommendation_scores(self, user: int, algorithm: str, neighbors: int):
        positive = self.graph["positive"][user]
        if not positive.nnz:
            raise ServiceUnavailable("INSUFFICIENT_HISTORY", "训练期没有 4 分及以上的评分记录")
        if algorithm == "content":
            genres = self.graph["genres"]
            preference = normalize(positive @ genres)
            return (preference @ normalize(genres).T).toarray().ravel()
        if algorithm == "item_item":
            return (positive @ self.similarities(neighbors)).toarray().ravel()
        raise ServiceUnavailable("INVALID_PARAMETER", "未登记的推荐算法")

    @lru_cache(maxsize=4)
    def similarities(self, neighbors: int):
        return top_edges(self.graph["item_similarity"], neighbors)

    def source(self, kind: str) -> dict:
        return {
            "source": self.report["sources"][kind],
            "training_cutoff": self.report["split"]["t1"],
            "data_version": self.report["data_version"],
            "graph_version": self.report["graph_version"],
        }

    def recommend(self, algorithm: str, user_id: int, count: int = 10, exclude_genres=(), neighbors: int = DEFAULTS["neighbors"]) -> dict:
        start = time.perf_counter()
        user = self.position("user", user_id)
        scores = self.recommendation_scores(user, algorithm, neighbors)
        scores[self.graph["ratings"][user].indices] = -np.inf
        excluded = set(exclude_genres)
        if excluded:
            for position, genres in enumerate(self.movie_genres):
                if excluded.intersection(genres):
                    scores[position] = -np.inf
        result = []
        for position in self.ordered(scores, count):
            if scores[position] <= 0:
                break
            result.append({
                **self.movie(position),
                "score": float(scores[position]),
                "evidence": self.recommendation_evidence(user, position, algorithm, neighbors),
            })
        if not result:
            raise ServiceUnavailable("NO_CANDIDATES", "没有满足排除条件且可评分的候选电影")
        return {
            "movies": result,
            "candidate_shortfall": max(count - len(result), 0),
            "parameters": {
                "count": count,
                "exclude_genres": list(exclude_genres),
                **({"neighbors": neighbors} if algorithm == "item_item" else {}),
            },
            "elapsed_seconds": time.perf_counter() - start,
        }

    def recommendation_evidence(self, user: int, target: int, algorithm: str, neighbors: int) -> list[dict]:
        positive = self.graph["positive"][user]
        target_genres = set(self.movie_genres[target])
        evidence = []
        similarities = self.similarities(neighbors) if algorithm == "item_item" else None
        for known, weight in zip(positive.indices, positive.data):
            shared = sorted(target_genres.intersection(self.movie_genres[known]))
            similarity = float(similarities[known, target]) if similarities is not None else None
            strength = (len(shared) if similarity is None else similarity) * float(weight)
            if strength > 0:
                entry = {
                    "history_movie": self.movie(known),
                    "candidate_movie": self.movie(target),
                    "user_id": int(self.user_ids[user]),
                    "rating": int(round(weight * 5)),
                    "shared_genres": shared,
                    "rated_relation": self.source("RATED"),
                }
                if similarity is None:
                    entry["genre_relation"] = self.source("IN_GENRE")
                else:
                    pair = self.graph["positive"][:, [known, target]]
                    witnesses = pair[:, 0].multiply(pair[:, 1]).tocoo().row[:3]
                    entry.update({
                        "co_rating_similarity": similarity,
                        "co_rating_witnesses": [
                            {
                                "user_id": int(self.user_ids[i]),
                                "history_movie_rating": int(self.graph["ratings"][i, known]),
                                "candidate_movie_rating": int(self.graph["ratings"][i, target]),
                            }
                            for i in witnesses
                        ],
                    })
                evidence.append((strength, entry))
        evidence.sort(key=lambda item: (-item[0], item[1]["history_movie"]["movie_id"]))
        return [entry for _, entry in evidence[:3]]

    @lru_cache(maxsize=1)
    def community_features(self):
        projection = self.graph["projection"]
        width = min(24, projection.shape[1] - 1)
        with threadpool_limits(limits=2):
            embedding = TruncatedSVD(n_components=width, random_state=42).fit_transform(normalize(projection))
        return normalize(embedding)

    @lru_cache(maxsize=1)
    def network(self):
        return nx.from_scipy_sparse_array(self.graph["projection"])

    @lru_cache(maxsize=12)
    def partition(self, algorithm: str, groups: int):
        features = self.community_features()
        if not 2 <= groups < len(features):
            raise ServiceUnavailable("INVALID_PARAMETER", "社区数须大于等于 2 且小于电影数量")
        start = time.perf_counter()
        if algorithm == "kmeans":
            with threadpool_limits(limits=2):
                labels = KMeans(n_clusters=groups, random_state=42, n_init=10).fit_predict(features)
        elif algorithm == "agglomerative":
            labels = AgglomerativeClustering(n_clusters=groups, linkage="ward").fit_predict(features)
        else:
            raise ServiceUnavailable("INVALID_PARAMETER", "未登记的社区发现算法")
        elapsed = time.perf_counter() - start
        sets = [set(np.flatnonzero(labels == group)) for group in sorted(set(labels))]
        modularity = nx.community.modularity(self.network(), sets, weight="weight")
        return labels, {
            "modularity": float(modularity),
            "community_count": len(sets),
            "elapsed_seconds": elapsed,
            "embedding_dimensions": int(features.shape[1]),
            "embedding_bytes": int(features.nbytes),
        }

    def community(self, algorithm: str, movie_id: int | None = None, community_id: int | None = None, groups: int = DEFAULTS["communities"]) -> dict:
        labels, metrics = self.partition(algorithm, groups)
        degree = np.asarray(self.graph["projection"].sum(axis=1)).ravel()
        summary, members = [], {}
        for group in sorted(set(labels)):
            positions = sorted(np.flatnonzero(labels == group), key=lambda p: (-degree[p], self.movie_ids[p]))
            members[int(group)] = positions
            within = self.graph["projection"][positions, :][:, positions]
            summary.append({
                "community_id": int(group),
                "movie_count": len(positions),
                "internal_edges": int(within.nnz // 2),
                "internal_weight": float(within.sum() / 2),
                "representatives": [self.movie(p) for p in positions[:3]],
            })
        if movie_id is not None:
            community_id = int(labels[self.position("movie", movie_id)])
        selected = summary[0]["community_id"] if community_id is None else community_id
        if selected not in members:
            raise ServiceUnavailable("UNKNOWN_ID", f"该算法结果中没有社区 {selected}")
        if movie_id is not None:
            focus = self.position("movie", movie_id)
            chosen = [focus] + [p for p in members[selected] if p != focus][:11]
        else:
            chosen = members[selected][:12]
        return {
            "communities": summary,
            "selected_community": selected,
            "subgraph": self.subgraph(chosen),
            "parameters": {"communities": groups},
            "metrics": metrics,
        }

    def subgraph(self, positions: list[int]) -> dict:
        section = self.graph["projection"][positions, :][:, positions]
        upper = section.tocoo()
        return {
            "nodes": [self.movie(p) for p in positions],
            "edges": [
                {
                    "source": int(self.movie_ids[positions[a]]),
                    "target": int(self.movie_ids[positions[b]]),
                    "weight": float(weight),
                }
                for a, b, weight in zip(upper.row, upper.col, upper.data)
                if a < b
            ],
            "provenance": self.source("MOVIE_SIMILARITY"),
        }

    def movie_subgraph(self, movie_ids: list[int], seed_movie_id: int | None = None) -> dict:
        ordered_ids: list[int] = []
        if seed_movie_id is not None and seed_movie_id in self.movie_index:
            ordered_ids.append(seed_movie_id)
        for mid in movie_ids:
            if mid in self.movie_index and mid not in ordered_ids:
                ordered_ids.append(mid)
        positions = [self.movie_index[mid] for mid in ordered_ids[:36]]
        if not positions:
            return {"nodes": [], "edges": [], "provenance": self.source("MOVIE_SIMILARITY")}
        return self.subgraph(positions)

    def overview_subgraph(self, limit: int = 20) -> dict:
        projection = self.graph["projection"]
        degree = np.asarray(projection.sum(axis=1)).ravel()
        top_pos = [int(p) for p in np.argsort(-degree)[:limit]]
        sg = self.subgraph(top_pos)
        # Keep the strongest edges for clean visual readability
        edges = sorted(sg["edges"], key=lambda e: -e["weight"])[: min(len(sg["edges"]), limit * 3)]
        genre_counts: dict[str, int] = {}
        for node in sg["nodes"]:
            for g in node.get("genres") or []:
                genre_counts[g] = genre_counts.get(g, 0) + 1
        top_genres = [g for g, _ in sorted(genre_counts.items(), key=lambda x: -x[1])[:6]]
        genre_edges = []
        for node in sg["nodes"]:
            for g in node.get("genres") or []:
                if g in top_genres:
                    genre_edges.append({"source": node["movie_id"], "genre": g})
        return {
            "status": "SUCCESS",
            "nodes": [
                {**self.movie(p), "degree": round(float(degree[p]), 3)}
                for p in top_pos
            ],
            "edges": edges,
            "genres": [{"key": g, "count": genre_counts[g]} for g in top_genres],
            "genre_edges": genre_edges,
            "totals": {
                "users": int(self.report["entities"]["users"]),
                "movies": int(self.report["entities"]["movies"]),
                "genres": int(self.report["entities"]["genres"]),
                "rated": int(self.report["relations"]["RATED"]),
                "in_genre": int(self.report["relations"]["IN_GENRE"]),
                "similarity": int(self.report["relations"]["MOVIE_SIMILARITY"]),
            },
        }

    def seeds(self, movie_id: int | None, user_id: int | None, genre: str | None):
        seed = np.ones(len(self.movie_ids), dtype=float)
        if movie_id is not None:
            seed.fill(0)
            seed[self.position("movie", movie_id)] = 1
        elif user_id is not None:
            seed = self.graph["positive"][self.position("user", user_id)].toarray().ravel().astype(float)
        elif genre is not None:
            if genre not in self.graph["genre_names"]:
                raise ServiceUnavailable("UNKNOWN_ID", f"未知电影类型：{genre}")
            seed = self.graph["genres"][:, [self.graph["genre_names"].index(genre)]].toarray().ravel().astype(float)
        if not seed.sum():
            raise ServiceUnavailable("INSUFFICIENT_HISTORY", "查询范围内没有可用的起始节点")
        return seed / seed.sum()

    @lru_cache(maxsize=1)
    def transitions(self):
        projection = self.graph["projection"]
        row_sums = np.asarray(projection.sum(axis=1)).ravel()
        transitions = normalize(projection.astype(np.float64), norm="l1")
        return transitions.T.tocsr(), row_sums == 0

    def link(self, algorithm: str, count: int = 10, movie_id: int | None = None, user_id: int | None = None, genre: str | None = None, steps: int = DEFAULTS["steps"], damping: float = DEFAULTS["damping"]) -> dict:
        start = time.perf_counter()
        seed = self.seeds(movie_id, user_id, genre)
        transition, isolated = self.transitions()
        if all(isolated[seed > 0]):
            raise ServiceUnavailable("NO_CONNECTIONS", "查询的起始节点没有有效连接")
        probability = seed.copy()
        if algorithm == "pagerank":
            for iterations in range(1, PAGERANK_MAX_ITERATIONS + 1):
                updated = damping * (transition @ probability + probability[isolated].sum() * seed) + (1 - damping) * seed
                diff = np.abs(updated - probability).sum()
                probability = updated
                if diff < PAGERANK_TOLERANCE:
                    break
            else:
                raise ServiceUnavailable("NOT_COMPLETED", f"PageRank 在 {PAGERANK_MAX_ITERATIONS} 次迭代内未收敛")
            score_explanation = "带重启概率的稳态访问概率"
            parameters = {"damping": damping, "iterations": iterations, "tolerance": PAGERANK_TOLERANCE}
        elif algorithm == "random_walk":
            total = np.zeros_like(probability)
            for _ in range(steps):
                probability = transition @ probability + probability[isolated].sum() * seed
                total += probability
            probability = total / steps
            score_explanation = "有限步随机游走的平均访问概率"
            parameters = {"steps": steps}
        else:
            raise ServiceUnavailable("INVALID_PARAMETER", "未登记的链接分析算法")
        probability_sum = float(probability.sum())
        if movie_id is not None:
            probability[self.position("movie", movie_id)] = 0
        chosen = [position for position in self.ordered(probability, count) if probability[position] > 0]
        return {
            "movies": [{**self.movie(i), "score": float(probability[i])} for i in chosen],
            "score_explanation": score_explanation,
            "parameters": {**parameters, "count": count},
            "metrics": {
                "probability_mass": probability_sum,
                "ranked_nodes": int(np.count_nonzero(probability)),
                "matrix_bytes": int(transition.data.nbytes + transition.indices.nbytes + transition.indptr.nbytes),
            },
            "elapsed_seconds": time.perf_counter() - start,
        }

    def run(self, task: str, algorithm: str, **parameters) -> dict:
        dispatch = {
            ("recommend", "content"): lambda **p: self.recommend("content", **p),
            ("recommend", "item_item"): lambda **p: self.recommend("item_item", **p),
            ("community", "kmeans"): lambda **p: self.community("kmeans", **p),
            ("community", "agglomerative"): lambda **p: self.community("agglomerative", **p),
            ("link", "pagerank"): lambda **p: self.link("pagerank", **p),
            ("link", "random_walk"): lambda **p: self.link("random_walk", **p),
        }
        if (task, algorithm) not in dispatch:
            raise ServiceUnavailable("INVALID_PARAMETER", "任务与图谱算法不匹配")
        return {
            "status": "SUCCESS",
            "task": task,
            "algorithm": algorithm,
            "graph_version": self.report["graph_version"],
            "algorithm_version": ALGORITHM_VERSION,
            **dispatch[task, algorithm](**parameters),
        }


_tools_cache: tuple[str, GraphTools] | None = None


def tools_ready() -> GraphTools:
    """Return a cached GraphTools instance bound to the latest verified graph."""
    global _tools_cache
    graph = load_verified_graph()
    version = graph["report"]["graph_version"]
    if _tools_cache is None or _tools_cache[0] != version:
        _tools_cache = (version, GraphTools(graph))
    return _tools_cache[1]


def active_evaluation(tools: GraphTools) -> dict | None:
    path = eval_report_file()
    if not path.is_file():
        return None
    report = read_json(path)
    return (
        report
        if report.get("graph_version") == tools.report["graph_version"]
        and report.get("algorithm_version") == ALGORITHM_VERSION
        else None
    )


def inspect_graph() -> dict:
    try:
        tools = tools_ready()
        evaluation = active_evaluation(tools)
        return {
            **tools.report,
            "evaluation_ready": evaluation is not None,
            "evaluation_summary": evaluation.get("test") if evaluation else None,
            "selected_parameters": evaluation.get("selected") if evaluation else DEFAULTS,
        }
    except ServiceUnavailable as error:
        return {"status": error.status, "reason": str(error), "evaluation_ready": False}
