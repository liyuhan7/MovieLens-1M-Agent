"""Build and validate the training-only MovieLens graph and movie projection."""
import argparse
import hashlib
import json
import os
import uuid
from pathlib import Path

import joblib
import numpy as np
from scipy import sparse
from sklearn.preprocessing import normalize

from iteration2 import train

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "outputs" / "iteration3"
GRAPH_FILE = WORK / "graph.joblib"
GRAPH_REPORT = WORK / "graph-report.json"
EVAL_REPORT = WORK / "evaluation.json"
DEFAULT_UPSTREAM = WORK / "upstream"
TABLES = ("ratings", "users", "movies")
PROJECTION = {"co_rating_weight": 0.75, "genre_weight": 0.25, "top_neighbors": 20}


class Unavailable(ValueError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def atomic_write(path, writer):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        writer(temporary)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def write_json(path, data):
    atomic_write(path, lambda output: output.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"))


def top_edges(matrix, count):
    matrix = matrix.tocsr(copy=True)
    matrix.setdiag(0)
    matrix.eliminate_zeros()
    rows, cols, weights = [], [], []
    for row in range(matrix.shape[0]):
        low, high = matrix.indptr[row:row + 2]
        indices, scores = matrix.indices[low:high], matrix.data[low:high]
        top = np.lexsort((indices, -scores))[:count]
        rows.extend([row] * len(top))
        cols.extend(indices[top])
        weights.extend(scores[top])
    directed = sparse.csr_matrix((np.asarray(weights, np.float32), (rows, cols)), shape=matrix.shape)
    return directed.maximum(directed.T).tocsr()


def source_snapshot(upstream):
    source, artifacts = upstream / "source", upstream / "artifacts"
    required = [source / "iteration1-report.json", artifacts / "report.json", artifacts / "models.joblib"]
    required.extend(source / f"{name}.dat" for name in TABLES)
    missing = [str(path) for path in required if not path.is_file()]
    if missing:
        raise Unavailable("DATA_UNAVAILABLE", "缺少前两轮产物：" + "、".join(missing))
    train.SOURCE = source
    clean, tables = train.load_source()
    learning = read_json(artifacts / "report.json")
    lineage = {
        "source_run_id": clean["run_id"], "input_data_version": clean["output_data_version"],
        "rule_version": clean["rule_version"], "metric_version": clean["metric_version"],
        "split": clean["split"],
    }
    if learning.get("status") != "SUCCESS" or any(learning.get(k) != v for k, v in lineage.items()):
        raise Unavailable("VERSION_MISMATCH", "清洗报告、评价报告或时间切分不匹配")
    model = joblib.load(artifacts / "models.joblib")
    if set(model["classification"]) != {"logistic_regression", "decision_tree"}:
        raise Unavailable("VERSION_MISMATCH", "迭代二分类模型不完整")
    return clean, learning, tables, model, sha256(artifacts / "models.joblib")


def check_derived(users, model, counts):
    ids = np.asarray(model["profile_ids"])
    cluster = model["cluster"]
    eligible = np.asarray(model["eligible"], dtype=bool)
    if (len(set(ids)) != len(ids) or set(ids) != set(users.user_id) or
            len(ids) != len(model["profiles"]) or len(ids) != len(eligible) or
            len(ids) != len(model["counts"]) or
            not np.array_equal(np.asarray(model["counts"]), counts.reindex(ids, fill_value=0).to_numpy()) or
            not np.array_equal(eligible, np.asarray(model["counts"]) >= 20) or
            not np.array_equal(ids[eligible], cluster["ids"]) or
            set(cluster["labels"]) != {"kmeans", "dbscan"} or
            set(model["coordinates"]) != {"pca", "truncated_svd"}):
        raise Unavailable("VERSION_MISMATCH", "用户画像和训练期评分不匹配")
    arrays = [*cluster["labels"].values(), *model["coordinates"].values()]
    if any(len(values) != int(eligible.sum()) or not np.isfinite(values).all() for values in arrays):
        raise Unavailable("VERSION_MISMATCH", "群体或降维结果与合格用户不匹配")
    if not np.isfinite(model["profiles"]).all():
        raise Unavailable("VERSION_MISMATCH", "用户画像含非有限数值")


def build(upstream=DEFAULT_UPSTREAM):
    clean, learning, tables, model, model_hash = source_snapshot(upstream)
    ratings, users, movies = (tables[key] for key in TABLES)
    train_ratings = ratings.loc[ratings.timestamp <= train.T1].copy()
    bad = {
        "duplicate_rating_pairs": int(train_ratings.duplicated(["user_id", "movie_id"]).sum()),
        "duplicate_user_ids": int(users.user_id.duplicated().sum()),
        "duplicate_movie_ids": int(movies.movie_id.duplicated().sum()),
        "orphan_users": int((~train_ratings.user_id.isin(users.user_id)).sum()),
        "orphan_movies": int((~train_ratings.movie_id.isin(movies.movie_id)).sum()),
        "invalid_ratings": int((~train_ratings.rating.isin(range(1, 6))).sum()),
        "future_rating_edges": int((train_ratings.timestamp > train.T1).sum()),
    }
    if any(bad.values()) or train_ratings.empty or len(train_ratings) != clean["split"]["train"]:
        raise Unavailable("GRAPH_VALIDATION_FAILED", "训练评分校验失败：" + str(bad))
    counts = train_ratings.groupby("user_id").size()
    check_derived(users, model, counts)
    users = users.loc[users.user_id.isin(train_ratings.user_id)].sort_values("user_id").set_index("user_id")
    movies = movies.loc[movies.movie_id.isin(train_ratings.movie_id)].sort_values("movie_id").set_index("movie_id")
    users["zip"] = users["zip"].fillna("").astype(str)
    known_genres = list(train.GENRES)
    genre_ids = {name: i for i, name in enumerate(known_genres)}
    movie_genres = [tuple(value.split("|")) if isinstance(value, str) and value else () for value in movies.genres]
    unknown = sorted({g for names in movie_genres for g in names if g not in genre_ids})
    if unknown or any(len(set(names)) != len(names) for names in movie_genres):
        raise Unavailable("GRAPH_VALIDATION_FAILED", f"类型值非法或重复：{unknown}")
    genre_rows = [i for i, names in enumerate(movie_genres) for _ in names]
    genre_cols = [genre_ids[g] for names in movie_genres for g in names]
    genres = sparse.csr_matrix((np.ones(len(genre_rows), np.float32), (genre_rows, genre_cols)),
                               shape=(len(movies), len(known_genres)))
    user_pos = users.index.get_indexer(train_ratings.user_id)
    movie_pos = movies.index.get_indexer(train_ratings.movie_id)
    ratings_matrix = sparse.csr_matrix((train_ratings.rating.to_numpy(dtype=np.float32), (user_pos, movie_pos)),
                                       shape=(len(users), len(movies)))
    positive = ratings_matrix.copy()
    positive.data = np.where(positive.data >= 4, positive.data / 5, 0).astype(np.float32)
    positive.eliminate_zeros()
    normalized_movies = normalize(positive.T.tocsr())
    co_rating = (normalized_movies @ normalized_movies.T).tocsr()
    normalized_genres = normalize(genres)
    genre_similarity = (normalized_genres @ normalized_genres.T).tocsr()
    projection = top_edges(PROJECTION["co_rating_weight"] * co_rating +
                           PROJECTION["genre_weight"] * genre_similarity, PROJECTION["top_neighbors"])
    item_similarity = top_edges(co_rating, 60)
    if not projection.nnz or (projection != projection.T).nnz or not np.isfinite(projection.data).all():
        raise Unavailable("GRAPH_VALIDATION_FAILED", "电影投影为空、含无效分数或不对称")
    identifiers = {
        "data_version": clean["output_data_version"], "source_run_id": clean["run_id"],
        "model_version": learning["model_version"], "model_sha256": model_hash,
        "rule_version": clean["rule_version"], "metric_version": clean["metric_version"],
        "split": clean["split"], "table_sha256": clean["cleaned_sha256"],
        "projection": PROJECTION, "builder_sha256": sha256(Path(__file__)),
    }
    version = "kg-" + hashlib.sha256(json.dumps(identifiers, sort_keys=True).encode()).hexdigest()[:16]
    report = {
        "status": "READY", "graph_version": version, **identifiers,
        "entities": {"users": len(users), "movies": len(movies), "genres": len(known_genres)},
        "relations": {"RATED": int(ratings_matrix.nnz), "IN_GENRE": int(genres.nnz),
                      "MOVIE_SIMILARITY": int(projection.nnz // 2)},
        "coverage": {"users_without_training_events": len(tables["users"]) - len(users),
                     "movies_without_training_events": len(tables["movies"]) - len(movies),
                     "users_with_derived_clusters": int(np.sum(model["eligible"])),
                     "isolated_movie_nodes": int(np.sum(np.diff(projection.indptr) == 0)),
                     "held_out_ratings": clean["split"]["valid"] + clean["split"]["test"]},
        "validation": {**bad, "max_rating_timestamp": int(train_ratings.timestamp.max()), "passed": True},
        "r7_time_audit": clean.get("r7_time_audit"),
        "sources": {"User": "users.dat", "Movie": "movies.dat", "Genre": "movies.dat:Genres",
                    "RATED": "ratings.dat", "IN_GENRE": "movies.dat:Genres",
                    "MOVIE_SIMILARITY": "RATED and IN_GENRE", "user_analytics": "models.joblib"},
        "limitations": ["用户属性和电影类型来自静态表，无独立时间戳",
                        "人口属性由用户自愿提供且未经核验", "建图只纳入训练期有评分的用户和电影"],
    }
    graph = {
        "report": report, "users": users, "movies": movies, "genre_names": known_genres,
        "movie_genres": movie_genres, "users_ids": users.index.to_numpy(), "movies_ids": movies.index.to_numpy(),
        "r_edges": train_ratings, "ratings": ratings_matrix, "positive": positive,
        "genres": genres, "projection": projection, "item_similarity": item_similarity,
        "derived": {"ids": model["profile_ids"], "profiles": model["profiles"],
                    "eligible_ids": model["cluster"]["ids"], "labels": model["cluster"]["labels"],
                    "coordinates": model["coordinates"]},
    }
    atomic_write(GRAPH_FILE, lambda path: joblib.dump(graph, path, compress=3))
    write_json(GRAPH_REPORT, report)
    return report


def load_graph(path=GRAPH_FILE):
    if not path.is_file():
        raise Unavailable("GRAPH_NOT_READY", "知识图谱尚未构建，请先构建并校验")
    graph = joblib.load(path)
    report = graph["report"]
    if report["status"] != "READY" or not report["validation"]["passed"]:
        raise Unavailable("GRAPH_VALIDATION_FAILED", "知识图谱校验未通过")
    return graph


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", type=Path, default=DEFAULT_UPSTREAM)
    options = parser.parse_args()
    write_json(GRAPH_REPORT, {"status": "BUILDING"})
    try:
        report = build(options.upstream)
    except Exception as error:
        status = error.status if isinstance(error, Unavailable) else "GRAPH_VALIDATION_FAILED"
        write_json(GRAPH_REPORT, {"status": status, "reason": str(error)})
        raise
    print(json.dumps(report, ensure_ascii=False, indent=2))
