"""MovieLens knowledge graph builder, 7-point validator, movie projection, and verified loader."""
from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path
from typing import Any

import joblib
import numpy as np
from scipy import sparse
from sklearn.preprocessing import normalize

from movielens_agent.cleaning import load_verified_tables
from movielens_agent.config import GENRES, T1, TABLES, analytics_dir, cleaning_dir, graph_dir
from movielens_agent.provenance import (
    ServiceUnavailable,
    atomic_write,
    file_signatures,
    read_json,
    sha256,
    write_json,
)

PROJECTION = {"co_rating_weight": 0.75, "genre_weight": 0.25, "top_neighbors": 20}


def graph_file() -> Path:
    return graph_dir() / "graph.joblib"


def graph_report_file() -> Path:
    return graph_dir() / "report.json"


def eval_report_file() -> Path:
    return graph_dir() / "evaluation.json"


def top_edges(matrix, count: int):
    matrix = matrix.tocsr(copy=True)
    matrix.setdiag(0)
    matrix.eliminate_zeros()
    rows, cols, weights = [], [], []
    for row in range(matrix.shape[0]):
        low, high = matrix.indptr[row : row + 2]
        indices, scores = matrix.indices[low:high], matrix.data[low:high]
        top = np.lexsort((indices, -scores))[:count]
        rows.extend([row] * len(top))
        cols.extend(indices[top])
        weights.extend(scores[top])
    directed = sparse.csr_matrix((np.asarray(weights, np.float32), (rows, cols)), shape=matrix.shape)
    return directed.maximum(directed.T).tocsr()


def _source_snapshot():
    src = cleaning_dir()
    art = analytics_dir()
    required = [src / "report.json", art / "report.json", art / "models.joblib", *(src / f"{t}.dat" for t in TABLES)]
    missing = [str(p.name) for p in required if not p.is_file()]
    if missing:
        raise ServiceUnavailable("DATA_UNAVAILABLE", "缺少前置清洗或用户分析产物：" + "、".join(missing))
    clean, tables = load_verified_tables(src)
    learning = read_json(art / "report.json")
    lineage = {
        "source_run_id": clean["run_id"],
        "input_data_version": clean["output_data_version"],
        "rule_version": clean["rule_version"],
        "metric_version": clean["metric_version"],
        "split": clean["split"],
    }
    if learning.get("status") != "SUCCESS" or any(learning.get(k) != v for k, v in lineage.items()):
        raise ServiceUnavailable("VERSION_MISMATCH", "清洗报告、用户分析报告或时间切分不匹配")
    model = joblib.load(art / "models.joblib")
    if set(model["classification"]) != {"logistic_regression", "decision_tree"}:
        raise ServiceUnavailable("VERSION_MISMATCH", "分类模型不完整")
    return clean, learning, tables, model, sha256(art / "models.joblib")


def _check_derived(users, model, counts) -> None:
    ids = np.asarray(model["profile_ids"])
    cluster = model["cluster"]
    eligible = np.asarray(model["eligible"], dtype=bool)
    if (
        len(set(ids)) != len(ids)
        or set(ids) != set(users.user_id)
        or len(ids) != len(model["profiles"])
        or len(ids) != len(eligible)
        or len(ids) != len(model["counts"])
        or not np.array_equal(np.asarray(model["counts"]), counts.reindex(ids, fill_value=0).to_numpy())
        or not np.array_equal(eligible, np.asarray(model["counts"]) >= 20)
        or not np.array_equal(ids[eligible], cluster["ids"])
        or set(cluster["labels"]) != {"kmeans", "dbscan"}
        or set(model["coordinates"]) != {"pca", "truncated_svd"}
    ):
        raise ServiceUnavailable("VERSION_MISMATCH", "用户画像与训练期评分记录不匹配")
    arrays = [*cluster["labels"].values(), *model["coordinates"].values()]
    if any(len(values) != int(eligible.sum()) or not np.isfinite(values).all() for values in arrays):
        raise ServiceUnavailable("VERSION_MISMATCH", "群体标签或降维坐标与合格用户集合不匹配")
    if not np.isfinite(model["profiles"]).all():
        raise ServiceUnavailable("VERSION_MISMATCH", "用户画像包含非有限数值")


def build() -> dict[str, Any]:
    """Build and validate the training-only movie knowledge graph and movie similarity projection."""
    clean, learning, tables, model, model_hash = _source_snapshot()
    ratings, users, movies = (tables[key] for key in TABLES)
    train_ratings = ratings.loc[ratings.timestamp <= T1].copy()
    checks = {
        "duplicate_rating_pairs": int(train_ratings.duplicated(["user_id", "movie_id"]).sum()),
        "duplicate_user_ids": int(users.user_id.duplicated().sum()),
        "duplicate_movie_ids": int(movies.movie_id.duplicated().sum()),
        "orphan_users": int((~train_ratings.user_id.isin(users.user_id)).sum()),
        "orphan_movies": int((~train_ratings.movie_id.isin(movies.movie_id)).sum()),
        "invalid_ratings": int((~train_ratings.rating.isin(range(1, 6))).sum()),
        "future_rating_edges": int((train_ratings.timestamp > T1).sum()),
    }
    if any(checks.values()) or train_ratings.empty or len(train_ratings) != clean["split"]["train"]:
        raise ServiceUnavailable("GRAPH_VALIDATION_FAILED", f"训练期评分图校验未通过：{checks}")

    counts = train_ratings.groupby("user_id").size()
    _check_derived(users, model, counts)

    users = users.loc[users.user_id.isin(train_ratings.user_id)].sort_values("user_id").set_index("user_id")
    movies = movies.loc[movies.movie_id.isin(train_ratings.movie_id)].sort_values("movie_id").set_index("movie_id")
    users["zip"] = users["zip"].fillna("").astype(str)

    known_genres = list(GENRES)
    genre_ids = {name: i for i, name in enumerate(known_genres)}
    movie_genres = [tuple(value.split("|")) if isinstance(value, str) and value else () for value in movies.genres]
    unknown = sorted({g for names in movie_genres for g in names if g not in genre_ids})
    if unknown or any(len(set(names)) != len(names) for names in movie_genres):
        raise ServiceUnavailable("GRAPH_VALIDATION_FAILED", f"电影类型值非法或重复：{unknown}")

    genre_rows = [i for i, names in enumerate(movie_genres) for _ in names]
    genre_cols = [genre_ids[g] for names in movie_genres for g in names]
    genres_mat = sparse.csr_matrix((np.ones(len(genre_rows), np.float32), (genre_rows, genre_cols)), shape=(len(movies), len(known_genres)))

    user_pos = users.index.get_indexer(train_ratings.user_id)
    movie_pos = movies.index.get_indexer(train_ratings.movie_id)
    ratings_matrix = sparse.csr_matrix(
        (train_ratings.rating.to_numpy(dtype=np.float32), (user_pos, movie_pos)),
        shape=(len(users), len(movies)),
    )
    positive = ratings_matrix.copy()
    positive.data = np.where(positive.data >= 4, positive.data / 5, 0).astype(np.float32)
    positive.eliminate_zeros()

    normalized_movies = normalize(positive.T.tocsr())
    co_rating = (normalized_movies @ normalized_movies.T).tocsr()
    normalized_genres = normalize(genres_mat)
    genre_similarity = (normalized_genres @ normalized_genres.T).tocsr()
    projection = top_edges(
        PROJECTION["co_rating_weight"] * co_rating + PROJECTION["genre_weight"] * genre_similarity,
        PROJECTION["top_neighbors"],
    )
    item_similarity = top_edges(co_rating, 60)
    if not projection.nnz or (projection != projection.T).nnz or not np.isfinite(projection.data).all():
        raise ServiceUnavailable("GRAPH_VALIDATION_FAILED", "电影投影图为空、含非有限权重或不对称")

    identifiers = {
        "data_version": clean["output_data_version"],
        "source_run_id": clean["run_id"],
        "model_version": learning["model_version"],
        "model_sha256": model_hash,
        "rule_version": clean["rule_version"],
        "metric_version": clean["metric_version"],
        "split": clean["split"],
        "table_sha256": clean["cleaned_sha256"],
        "projection": PROJECTION,
        "builder_sha256": sha256(Path(__file__)),
    }
    version = "kg-" + hashlib.sha256(json.dumps(identifiers, sort_keys=True).encode()).hexdigest()[:16]
    report = {
        "status": "READY",
        "graph_version": version,
        **identifiers,
        "entities": {"users": len(users), "movies": len(movies), "genres": len(known_genres)},
        "relations": {
            "RATED": int(ratings_matrix.nnz),
            "IN_GENRE": int(genres_mat.nnz),
            "MOVIE_SIMILARITY": int(projection.nnz // 2),
        },
        "coverage": {
            "users_without_training_events": len(tables["users"]) - len(users),
            "movies_without_training_events": len(tables["movies"]) - len(movies),
            "users_with_derived_clusters": int(np.sum(model["eligible"])),
            "isolated_movie_nodes": int(np.sum(np.diff(projection.indptr) == 0)),
            "held_out_ratings": clean["split"]["valid"] + clean["split"]["test"],
        },
        "validation": {**checks, "max_rating_timestamp": int(train_ratings.timestamp.max()), "passed": True},
        "r7_time_audit": clean.get("r7_time_audit"),
        "sources": {
            "User": "users.dat",
            "Movie": "movies.dat",
            "Genre": "movies.dat:Genres",
            "RATED": "ratings.dat",
            "IN_GENRE": "movies.dat:Genres",
            "MOVIE_SIMILARITY": "RATED and IN_GENRE",
            "user_analytics": "models.joblib",
        },
        "limitations": [
            "用户属性和电影类型来自静态表，无独立时间戳。",
            "人口属性由用户自愿填写且未经独立核验。",
            "知识图谱仅纳入训练期有评分记录的用户与电影。",
        ],
    }
    graph = {
        "report": report,
        "users": users,
        "movies": movies,
        "genre_names": known_genres,
        "movie_genres": movie_genres,
        "users_ids": users.index.to_numpy(),
        "movies_ids": movies.index.to_numpy(),
        "r_edges": train_ratings,
        "ratings": ratings_matrix,
        "positive": positive,
        "genres": genres_mat,
        "projection": projection,
        "item_similarity": item_similarity,
        "derived": {
            "ids": model["profile_ids"],
            "profiles": model["profiles"],
            "eligible_ids": model["cluster"]["ids"],
            "labels": model["cluster"]["labels"],
            "coordinates": model["coordinates"],
        },
    }
    atomic_write(graph_file(), lambda path: joblib.dump(graph, path, compress=3))
    write_json(graph_report_file(), report)
    _load_verified_graph.cache_clear()
    return report


def load_raw_graph(path: Path | None = None) -> dict[str, Any]:
    target = path or graph_file()
    if not target.is_file():
        raise ServiceUnavailable("GRAPH_NOT_READY", "知识图谱尚未构建，请先运行图谱构建与校验")
    graph = joblib.load(target)
    report = graph["report"]
    if report["status"] != "READY" or not report["validation"]["passed"]:
        raise ServiceUnavailable("GRAPH_VALIDATION_FAILED", "知识图谱校验未通过")
    return graph


@lru_cache(maxsize=2)
def _load_verified_graph(signature: tuple[tuple[int, int], ...]) -> dict[str, Any]:
    report = read_json(graph_report_file())
    graph = load_raw_graph()
    if report["status"] != "READY" or report != graph["report"]:
        raise ServiceUnavailable("VERSION_MISMATCH", "图谱文件与校验报告不一致")
    src, art = cleaning_dir(), analytics_dir()
    clean, model = read_json(src / "report.json"), read_json(art / "report.json")
    if (
        clean["output_data_version"] != report["data_version"]
        or clean["run_id"] != report["source_run_id"]
        or model["model_version"] != report["model_version"]
        or clean["split"] != report["split"]
        or model["split"] != report["split"]
        or model["input_data_version"] != report["data_version"]
        or sha256(art / "models.joblib") != report["model_sha256"]
        or any(sha256(src / f"{name}.dat") != digest for name, digest in report["table_sha256"].items())
    ):
        raise ServiceUnavailable("VERSION_MISMATCH", "已发布图谱与当前清洗数据或用户模型版本不一致")
    return graph


def load_verified_graph() -> dict[str, Any]:
    src, art = cleaning_dir(), analytics_dir()
    required = [
        graph_file(),
        graph_report_file(),
        src / "report.json",
        art / "report.json",
        art / "models.joblib",
        *(src / f"{name}.dat" for name in TABLES),
    ]
    try:
        state = read_json(graph_report_file())
        if state["status"] != "READY":
            raise ServiceUnavailable(state["status"], state.get("reason", "知识图谱尚未构建完成"))
        return _load_verified_graph(file_signatures(required))
    except FileNotFoundError as exc:
        status = "GRAPH_NOT_READY" if not graph_report_file().is_file() else "DATA_UNAVAILABLE"
        raise ServiceUnavailable(status, f"缺少知识图谱或上游文件：{Path(exc.filename).name}") from None
    except (OSError, EOFError, ValueError, KeyError) as exc:
        if isinstance(exc, ServiceUnavailable):
            raise
        raise ServiceUnavailable("GRAPH_VALIDATION_FAILED", "无法读取知识图谱或校验报告") from exc


def main() -> None:
    write_json(graph_report_file(), {"status": "BUILDING"})
    try:
        report = build()
    except Exception as error:
        status = error.status if isinstance(error, ServiceUnavailable) else "GRAPH_VALIDATION_FAILED"
        write_json(graph_report_file(), {"status": status, "reason": str(error)})
        raise
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
