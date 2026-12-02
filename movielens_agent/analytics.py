"""User analytics engine: training and inference for classification, clustering, and reduction."""
from __future__ import annotations

import hashlib
import json
import pickle
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
from sklearn.cluster import DBSCAN, KMeans
from sklearn.decomposition import PCA, TruncatedSVD
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    adjusted_rand_score,
    f1_score,
    log_loss,
    normalized_mutual_info_score,
    roc_auc_score,
    silhouette_score,
)
from sklearn.preprocessing import StandardScaler
from sklearn.tree import DecisionTreeClassifier

from movielens_agent.cleaning import inspect_cleaning, load_verified_tables
from movielens_agent.config import GENRES, GENRE_ZH, T1, T2, TABLES, analytics_dir, cleaning_dir
from movielens_agent.provenance import (
    ServiceUnavailable,
    atomic_write,
    file_signatures,
    read_json,
    rounded,
    sha256,
    write_json,
)


def classification_metrics(y, p) -> dict[str, float]:
    p = np.asarray(p)
    return {
        "accuracy": rounded(accuracy_score(y, p >= 0.5)),
        "f1": rounded(f1_score(y, p >= 0.5)),
        "roc_auc": rounded(roc_auc_score(y, p)),
        "log_loss": rounded(log_loss(y, p)),
    }


def silhouette(x, labels) -> float | None:
    labels = np.asarray(labels)
    usable = labels >= 0
    unique = np.unique(labels[usable])
    if len(unique) < 2 or usable.sum() < len(unique) + 2:
        return None
    selected = np.flatnonzero(usable)
    if len(selected) > 1200:
        selected = np.random.default_rng(42).choice(selected, 1200, replace=False)
    return rounded(silhouette_score(x[selected], labels[selected]))


def cluster_metrics(x, labels) -> dict[str, Any]:
    labels = np.asarray(labels)
    return {
        "silhouette": silhouette(x, labels),
        "cluster_count": int(len(set(labels) - {-1})),
        "noise_ratio": rounded(np.mean(labels == -1)),
    }


def cluster_display_name(result: dict[str, Any]) -> str:
    if result.get("is_noise") or result.get("cluster_id") == -1:
        return "离群用户（未归入稳定群体）"
    genres = result.get("top_genres") or []
    return " · ".join(GENRE_ZH.get(name, name) for name in genres[:3]) + "偏好群" if genres else "已识别偏好群"


def movie_features(movies: pd.DataFrame) -> np.ndarray:
    g = np.zeros((len(movies), len(GENRES)), dtype=np.float32)
    for i, value in enumerate(movies.genres.fillna("")):
        for genre in str(value).split("|"):
            if genre in GENRES:
                g[i, GENRES.index(genre)] = 1
    year = movies.title.str.extract(r"\((\d{4})\)\s*$", expand=False).astype(float).fillna(1980)
    return np.column_stack([((year.to_numpy() - 1980) / 30).astype(np.float32), g])


def event_features(rows: pd.DataFrame, users: pd.DataFrame, movies: pd.DataFrame, stats: dict | None = None) -> np.ndarray:
    r = rows.copy()
    if stats is None:
        for key, prefix in (("user_id", "u"), ("movie_id", "m")):
            group = r.groupby(key, sort=False).rating
            r[prefix + "_n"] = group.cumcount()
            r[prefix + "_mean"] = (group.cumsum() - r.rating).div(r[prefix + "_n"].replace(0, np.nan)).fillna(3.5)
    else:
        for key, prefix in (("user_id", "u"), ("movie_id", "m")):
            joined = r[[key]].join(stats[prefix], on=key)
            r[prefix + "_n"] = joined["count"].fillna(0).to_numpy()
            r[prefix + "_mean"] = joined["mean"].fillna(3.5).to_numpy()
    u = users.set_index("user_id")
    m = movies.set_index("movie_id")
    user = u.loc[r.user_id].reset_index(drop=True)
    midx = m.index.get_indexer(r.movie_id)
    if np.any(midx < 0):
        raise RuntimeError("清洗评分存在未知电影 ID")
    mx = movie_features(m)[midx]
    numeric = np.column_stack([
        (user.gender.to_numpy() == "M").astype(np.float32),
        user.age.to_numpy(dtype=np.float32) / 56,
        user.occupation.to_numpy(dtype=np.float32) / 20,
        np.log1p(r.u_n.to_numpy(dtype=np.float32)) / 7,
        r.u_mean.to_numpy(dtype=np.float32) / 5,
        np.log1p(r.m_n.to_numpy(dtype=np.float32)) / 10,
        r.m_mean.to_numpy(dtype=np.float32) / 5,
    ])
    return np.column_stack([numeric, mx]).astype(np.float32)


def _train_classification(ratings, users, movies):
    train = ratings[ratings.timestamp <= T1].sort_values(
        ["timestamp", "user_id", "movie_id"], kind="stable"
    ).reset_index(drop=True)
    valid = ratings[(ratings.timestamp > T1) & (ratings.timestamp <= T2)]
    test = ratings[ratings.timestamp > T2]
    stats = {
        "u": train.groupby("user_id").rating.agg(["count", "mean"]),
        "m": train.groupby("movie_id").rating.agg(["count", "mean"]),
    }
    xtrain = event_features(train, users, movies)
    xvalid = event_features(valid, users, movies, stats)
    xtest = event_features(test, users, movies, stats)
    ytrain, yvalid, ytest = [(frame.rating >= 4).to_numpy(dtype=np.int8) for frame in (train, valid, test)]
    scaler = StandardScaler().fit(xtrain)
    a, b, c = [scaler.transform(x).astype(np.float32) for x in (xtrain, xvalid, xtest)]
    configs = {
        "logistic_regression": [
            ("C=0.1", LogisticRegression(C=0.1, max_iter=200)),
            ("C=1", LogisticRegression(C=1, max_iter=200)),
        ],
        "decision_tree": [
            ("depth=6", DecisionTreeClassifier(max_depth=6, min_samples_leaf=200, random_state=42)),
            ("depth=10", DecisionTreeClassifier(max_depth=10, min_samples_leaf=200, random_state=42)),
        ],
    }
    models, results = {}, {}
    for name, variants in configs.items():
        candidates = []
        for label, model in variants:
            started = time.perf_counter()
            model.fit(a, ytrain)
            metrics = classification_metrics(yvalid, model.predict_proba(b)[:, 1])
            candidates.append((metrics["roc_auc"], label, model, metrics, time.perf_counter() - started))
        _, label, chosen, valid_metrics, elapsed = max(candidates, key=lambda item: item[0])
        models[name] = {"model": chosen, "scaler": scaler}
        results[name] = {
            "parameters": chosen.get_params(),
            "selected": label,
            "validation_metrics": valid_metrics,
            "test_metrics": classification_metrics(ytest, chosen.predict_proba(c)[:, 1]),
            "fit_seconds": rounded(elapsed),
            "candidates": {item[1]: item[3] for item in candidates},
        }
    return models, results, stats, train


def _build_profiles(train, users, movies):
    ids = users.user_id.to_numpy(dtype=np.int32)
    index = pd.Index(ids).get_indexer(train.user_id)
    if np.any(index < 0):
        raise RuntimeError("清洗评分存在未知用户 ID")
    counts = np.bincount(index, minlength=len(ids)).astype(np.float32)
    sums = np.bincount(index, weights=train.rating, minlength=len(ids)).astype(np.float32)
    mean = np.divide(sums, counts, out=np.zeros_like(sums), where=counts > 0)
    genre_rows = movie_features(movies)[:, 1:]
    movie_index = pd.Index(movies.movie_id).get_indexer(train.movie_id)
    if np.any(movie_index < 0):
        raise RuntimeError("清洗评分存在未知电影 ID")
    genre_totals = np.zeros((len(ids), len(GENRES)), dtype=np.float32)
    genre_counts = np.zeros_like(genre_totals)
    rating_vals = train.rating.to_numpy(dtype=np.float32)
    for j in range(len(GENRES)):
        present = genre_rows[movie_index, j]
        np.add.at(genre_totals[:, j], index, present * rating_vals)
        np.add.at(genre_counts[:, j], index, present)
    preferences = np.divide(genre_totals, genre_counts, out=np.zeros_like(genre_totals), where=genre_counts > 0) / 5
    spread = train.groupby("user_id").rating.std().reindex(ids).fillna(0).to_numpy(dtype=np.float32)
    profile = np.column_stack([preferences, np.log1p(counts) / 8, mean / 5, spread / 2])
    eligible = counts >= 20
    return ids, profile.astype(np.float32), eligible, counts, mean


def _train_clustering(ids, profile, eligible, mean, valid, movies):
    fit_ids, fit_x = ids[eligible], profile[eligible]
    scaler = StandardScaler().fit(fit_x)
    x = scaler.transform(fit_x).astype(np.float32)
    user_positions = pd.Index(fit_ids).get_indexer(valid.user_id)
    usable = user_positions >= 0
    valid_users = user_positions[usable]
    valid_rows = valid.loc[usable]
    movie_positions = pd.Index(movies.movie_id).get_indexer(valid_rows.movie_id)
    if not len(valid_rows) or np.any(movie_positions < 0):
        raise RuntimeError("验证期评分或电影信息不可用，无法选择聚类参数")
    movie_genres = movie_features(movies)[movie_positions, 1:]
    genre_counts = np.maximum(movie_genres.sum(axis=1), 1)
    actual = valid_rows.rating.to_numpy(dtype=np.float32) / 5
    global_preference = fit_x[:, :len(GENRES)].mean(axis=0)

    def validation_error(labels):
        groups = np.unique(labels[labels >= 0])
        group_profiles = {group: fit_x[labels == group, :len(GENRES)].mean(axis=0) for group in groups}
        preferences = np.array([group_profiles.get(label, global_preference) for label in labels[valid_users]], dtype=np.float32)
        predicted = (preferences * movie_genres).sum(axis=1) / genre_counts
        return rounded(np.mean((predicted - actual) ** 2))

    selections = []
    for k in (4, 6, 8):
        model = KMeans(n_clusters=k, random_state=42, n_init=10).fit(x)
        selections.append((validation_error(model.labels_), k, model, silhouette(x, model.labels_)))
    _, k, km, _ = min(selections, key=lambda item: item[0])

    db_choices = []
    for eps in (2.5, 3.5, 4.5):
        model = DBSCAN(eps=eps, min_samples=12).fit(x)
        db_choices.append((validation_error(model.labels_), eps, model, cluster_metrics(x, model.labels_)))
    _, eps, db, db_metrics = min(db_choices, key=lambda item: item[0])

    labels = {"kmeans": km.labels_.astype(np.int16), "dbscan": db.labels_.astype(np.int16)}
    summaries = {}
    for name, assigned in labels.items():
        groups = {}
        for group in sorted(set(assigned) - {-1}):
            mask = assigned == group
            preferences = fit_x[mask, :len(GENRES)].mean(axis=0)
            top = [GENRES[j] for j in np.argsort(preferences)[-3:][::-1]]
            groups[str(int(group))] = {
                "user_count": int(mask.sum()),
                "mean_rating": rounded(mean[eligible][mask].mean()),
                "top_genres": top,
                "summary": f"偏好类型：{'、'.join(top)}；群体人数 {int(mask.sum())}",
            }
        summaries[name] = groups

    results = {
        "kmeans": {
            "parameters": {"n_clusters": k, "random_state": 42, "n_init": 10},
            "metrics": cluster_metrics(x, km.labels_),
            "validation_selection": {str(item[1]): item[0] for item in selections},
            "training_silhouette": {str(item[1]): item[3] for item in selections},
            "summaries": summaries["kmeans"],
        },
        "dbscan": {
            "parameters": {"eps": eps, "min_samples": 12},
            "metrics": db_metrics,
            "validation_selection": {str(item[1]): item[0] for item in db_choices},
            "training_metrics": {str(item[1]): item[3] for item in db_choices},
            "summaries": summaries["dbscan"],
        },
    }
    return {"ids": fit_ids, "x": x, "scaler": scaler, "labels": labels}, results


def _train_reduction(cluster_data):
    scaler = cluster_data["scaler"]
    x = (cluster_data["x"] + scaler.mean_ / scaler.scale_).astype(np.float32)
    original = cluster_data["labels"]["kmeans"]
    k = len(set(original))
    models, coordinates, results = {}, {}, {}
    for name, model in (("pca", PCA(n_components=2, random_state=42)), ("truncated_svd", TruncatedSVD(n_components=2, random_state=42))):
        started = time.perf_counter()
        reduced = model.fit_transform(x).astype(np.float32)
        reconstructed = model.inverse_transform(reduced)
        seconds = time.perf_counter() - started
        fitted = KMeans(n_clusters=k, n_init=10, random_state=42).fit(reduced)
        models[name] = model
        coordinates[name] = reduced
        results[name] = {
            "original_dimensions": int(x.shape[1]),
            "reduced_dimensions": 2,
            "explained_variance": rounded(np.sum(model.explained_variance_ratio_)),
            "reconstruction_rmse": rounded(np.sqrt(np.mean((x - reconstructed) ** 2))),
            "parameters": model.get_params(),
            "resource_usage": {
                "fit_seconds": rounded(seconds),
                "input_bytes": int(x.nbytes),
                "coordinate_bytes": int(reduced.nbytes),
                "model_bytes": len(pickle.dumps(model)),
            },
            "clustering_comparison": {
                "before": cluster_metrics(x, original),
                "after": cluster_metrics(reduced, fitted.labels_),
                "ari": rounded(adjusted_rand_score(original, fitted.labels_)),
                "nmi": rounded(normalized_mutual_info_score(original, fitted.labels_)),
            },
        }
    return models, coordinates, results


def train_all() -> dict[str, Any]:
    """Train and persist all 6 user-analytics models bound to outputs/workspace/cleaning."""
    started = time.perf_counter()
    source_report, tables = load_verified_tables()
    out_dir = analytics_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    ratings, users, movies = (tables[name] for name in TABLES)

    models, classification, stats, train = _train_classification(ratings, users, movies)
    ids, profile, eligible, counts, mean = _build_profiles(train, users, movies)
    valid = ratings[(ratings.timestamp > T1) & (ratings.timestamp <= T2)]
    cluster_data, clustering = _train_clustering(ids, profile, eligible, mean, valid, movies)
    reducers, coordinates, reduction = _train_reduction(cluster_data)

    version = "ua-" + hashlib.sha256(
        (
            source_report["output_data_version"]
            + "".join(source_report["cleaned_sha256"][t] for t in TABLES)
            + sha256(Path(__file__))
        ).encode()
    ).hexdigest()[:12]

    bundle = {
        "classification": models,
        "stats": stats,
        "users": users,
        "movies": movies,
        "cluster": cluster_data,
        "profiles": profile,
        "profile_ids": ids,
        "eligible": eligible,
        "counts": counts,
        "reducers": reducers,
        "coordinates": coordinates,
    }
    atomic_write(out_dir / "models.joblib", lambda p: joblib.dump(bundle, p, compress=3))
    report = {
        "status": "SUCCESS",
        "model_version": version,
        "source_run_id": source_report["run_id"],
        "input_data_version": source_report["output_data_version"],
        "rule_version": source_report["rule_version"],
        "metric_version": source_report["metric_version"],
        "split": source_report["split"],
        "classification": classification,
        "clustering": clustering,
        "reduction": reduction,
        "counts": {
            "train": int(len(train)),
            "valid": int(((ratings.timestamp > T1) & (ratings.timestamp <= T2)).sum()),
            "test": int((ratings.timestamp > T2).sum()),
            "profile_users": int(eligible.sum()),
        },
        "total_seconds": rounded(time.perf_counter() - started),
        "limitations": [
            "分类预测以发生评分为条件，不能预测用户是否会观看或评分。",
            "分类测试集仅用于最终评价；未知用户或电影无法预测。",
            "用户画像仅使用训练期评分；训练期少于 20 条评分的用户不参与分群。",
            "聚类无人工真实群体标签，轮廓系数仅衡量特征空间几何分离度。",
            "二维坐标仅展示压缩后的前两个方向；信息保留率不能代表语义完整。",
        ],
    }
    write_json(out_dir / "report.json", report)
    _load_cached_artifacts.cache_clear()
    return report


def inspect_analytics(cleaning_state: dict[str, Any] | None = None) -> dict[str, Any]:
    cleaning_state = cleaning_state or inspect_cleaning()
    if cleaning_state["status"] != "READY":
        return {"status": cleaning_state["status"], "reason": "上游清洗数据未就绪：" + cleaning_state.get("reason", "")}
    art_dir = analytics_dir()
    report_path = art_dir / "report.json"
    model_path = art_dir / "models.joblib"
    if not report_path.is_file() or not model_path.is_file():
        return {"status": "NOT_COMPLETED", "reason": "缺少已登记的用户分析模型或评价报告"}
    try:
        report = read_json(report_path)
    except (OSError, ValueError):
        return {"status": "DATA_UNAVAILABLE", "reason": "无法读取用户分析模型报告"}

    if (
        report.get("input_data_version") != cleaning_state.get("data_version")
        or report.get("source_run_id") != cleaning_state.get("source_run_id")
        or report.get("split") != cleaning_state.get("split")
    ):
        return {"status": "VERSION_MISMATCH", "reason": "用户分析模型与当前清洗数据版本或时间边界不一致"}

    return {
        "status": "READY",
        "model_version": report.get("model_version"),
        "input_data_version": report.get("input_data_version"),
        "split": report.get("split"),
        "counts": report.get("counts"),
        "classification": {
            alg: {
                "selected": info.get("selected"),
                "validation_metrics": info.get("validation_metrics"),
                "test_metrics": info.get("test_metrics"),
                "fit_seconds": info.get("fit_seconds"),
            }
            for alg, info in (report.get("classification") or {}).items()
        },
        "clustering": {
            alg: {
                "parameters": info.get("parameters"),
                "metrics": info.get("metrics"),
                "cluster_count": (info.get("metrics") or {}).get("cluster_count"),
            }
            for alg, info in (report.get("clustering") or {}).items()
        },
        "reduction": {
            alg: {
                "original_dimensions": info.get("original_dimensions"),
                "reduced_dimensions": info.get("reduced_dimensions"),
                "explained_variance": info.get("explained_variance"),
                "reconstruction_rmse": info.get("reconstruction_rmse"),
                "clustering_comparison": info.get("clustering_comparison"),
                "resource_usage": info.get("resource_usage"),
            }
            for alg, info in (report.get("reduction") or {}).items()
        },
        "limitations": report.get("limitations") or [],
    }


@lru_cache(maxsize=2)
def _load_cached_artifacts(signature: tuple[tuple[int, int], ...]):
    art_dir = analytics_dir()
    src_dir = cleaning_dir()
    report = read_json(art_dir / "report.json")
    source_report = read_json(src_dir / "report.json")
    if (
        source_report.get("run_id") != report.get("source_run_id")
        or source_report.get("output_data_version") != report.get("input_data_version")
        or source_report.get("split") != report.get("split")
    ):
        raise ServiceUnavailable("VERSION_MISMATCH", "清洗报告与用户分析模型版本不匹配")
    for name in TABLES:
        expected = (source_report.get("cleaned_sha256") or {}).get(name)
        if not expected or sha256(src_dir / f"{name}.dat") != expected:
            raise ServiceUnavailable("VERSION_MISMATCH", f"清洗文件 {name}.dat 与评估报告不匹配")
    return report, joblib.load(art_dir / "models.joblib")


def load_artifacts() -> tuple[dict[str, Any], dict[str, Any]]:
    art_dir = analytics_dir()
    src_dir = cleaning_dir()
    required = [
        art_dir / "report.json",
        art_dir / "models.joblib",
        src_dir / "report.json",
        *(src_dir / f"{name}.dat" for name in TABLES),
    ]
    missing = [p.name for p in required if not p.is_file()]
    if missing:
        raise ServiceUnavailable("NOT_COMPLETED", "缺少前置清洗数据或用户分析模型：" + "、".join(missing))
    return _load_cached_artifacts(file_signatures(required))


def _meta(report: dict[str, Any]) -> dict[str, Any]:
    return {
        "model_version": report["model_version"],
        "input_data_version": report["input_data_version"],
        "source_run_id": report["source_run_id"],
        "rule_version": report["rule_version"],
        "metric_version": report["metric_version"],
        "split": report["split"],
    }


def predict(user_id: int, movie_id: int, algorithm: str) -> dict[str, Any]:
    report, data = load_artifacts()
    if algorithm not in report["classification"]:
        return {"status": "INVALID_PARAMETER", "algorithm": algorithm, "reason": "未登记的分类算法"}
    users, movies = data["users"], data["movies"]
    if user_id not in set(users.user_id):
        return {"status": "UNKNOWN_USER", "algorithm": algorithm, "user_id": user_id, "movie_id": movie_id, "reason": f"UserID {user_id} 不存在"}
    if movie_id not in set(movies.movie_id):
        return {"status": "UNKNOWN_MOVIE", "algorithm": algorithm, "user_id": user_id, "movie_id": movie_id, "reason": f"MovieID {movie_id} 不存在"}
    row = pd.DataFrame({"user_id": [user_id], "movie_id": [movie_id], "rating": [0], "timestamp": [0]})
    features = event_features(row, users, movies, data["stats"])
    saved = data["classification"][algorithm]
    prob = float(saved["model"].predict_proba(saved["scaler"].transform(features))[:, 1][0])
    config = report["classification"][algorithm]
    movie_row = movies.loc[movies.movie_id == movie_id].iloc[0]
    u_stats = data["stats"]["u"]
    m_stats = data["stats"]["m"]
    u_count = int(u_stats.loc[user_id, "count"]) if user_id in u_stats.index else 0
    u_mean = rounded(float(u_stats.loc[user_id, "mean"]), 3) if user_id in u_stats.index else None
    m_count = int(m_stats.loc[movie_id, "count"]) if movie_id in m_stats.index else 0
    m_mean = rounded(float(m_stats.loc[movie_id, "mean"]), 3) if movie_id in m_stats.index else None
    return {
        "status": "SUCCESS",
        "algorithm": algorithm,
        "user_id": user_id,
        "movie_id": movie_id,
        "movie_title": str(movie_row["title"]),
        "movie_genres": str(movie_row["genres"]).split("|"),
        "result": {"predicted_class": int(prob >= 0.5), "positive_probability": rounded(prob)},
        "feature_context": {
            "feature_dimensions": int(features.shape[1]),
            "user_rating_count": u_count,
            "user_mean_rating": u_mean,
            "movie_rating_count": m_count,
            "movie_mean_rating": m_mean,
        },
        "parameters": config["parameters"],
        "metrics": config["test_metrics"],
        "validation_metrics": config["validation_metrics"],
        "limitations": "仅预测在发生评分时是否给出至少 4 分；用户与电影历史统计冻结在训练截止时间。",
        **_meta(report),
    }


def cluster(user_id: int, algorithm: str, n_clusters: int | None = None, eps: float | None = None, min_samples: int | None = None) -> dict[str, Any]:
    report, data = load_artifacts()
    if algorithm not in report["clustering"]:
        return {"status": "INVALID_PARAMETER", "algorithm": algorithm, "reason": "未登记的聚类算法"}
    ids = data["profile_ids"]
    pos_arr = np.flatnonzero(ids == user_id)
    if not len(pos_arr):
        return {"status": "UNKNOWN_USER", "algorithm": algorithm, "user_id": user_id, "reason": f"UserID {user_id} 不存在"}
    pos = int(pos_arr[0])
    if not bool(data["eligible"][pos]):
        return {
            "status": "INSUFFICIENT_HISTORY",
            "algorithm": algorithm,
            "user_id": user_id,
            "reason": f"用户 {user_id} 在训练期只有 {int(data['counts'][pos])} 条评分，低于 20 条分群门槛",
        }
    fit_pos = int(np.flatnonzero(data["cluster"]["ids"] == user_id)[0])
    custom = n_clusters is not None or eps is not None or min_samples is not None
    if algorithm == "kmeans" and (eps is not None or min_samples is not None):
        return {"status": "INVALID_PARAMETER", "algorithm": algorithm, "reason": "K-Means 只接受 n_clusters 参数"}
    if algorithm == "dbscan" and n_clusters is not None:
        return {"status": "INVALID_PARAMETER", "algorithm": algorithm, "reason": "DBSCAN 不接受 n_clusters 参数"}
    if n_clusters is not None and not 2 <= n_clusters <= 20:
        return {"status": "INVALID_PARAMETER", "algorithm": algorithm, "reason": "n_clusters 须为 2 到 20"}
    if eps is not None and not 0 < eps <= 20:
        return {"status": "INVALID_PARAMETER", "algorithm": algorithm, "reason": "eps 须在 0 到 20 之间"}
    if min_samples is not None and not 2 <= min_samples <= 100:
        return {"status": "INVALID_PARAMETER", "algorithm": algorithm, "reason": "min_samples 须为 2 到 100"}

    config = report["clustering"][algorithm]
    if custom:
        params = (
            {"n_clusters": n_clusters or config["parameters"]["n_clusters"]}
            if algorithm == "kmeans"
            else {
                "eps": eps if eps is not None else config["parameters"]["eps"],
                "min_samples": min_samples if min_samples is not None else config["parameters"]["min_samples"],
            }
        )
        key = hashlib.sha256((report["model_version"] + algorithm + json.dumps(params, sort_keys=True)).encode()).hexdigest()[:12]
        cache_dir = analytics_dir() / "cache" / "clusterings"
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache_npz, cache_json = cache_dir / f"{key}.npz", cache_dir / f"{key}.json"
        if cache_npz.is_file() and cache_json.is_file():
            labels = np.load(cache_npz)["labels"]
            metrics = read_json(cache_json)
        else:
            x = data["cluster"]["x"]
            fitted = (KMeans(n_clusters=params["n_clusters"], n_init=10, random_state=42) if algorithm == "kmeans" else DBSCAN(**params)).fit(x)
            labels = fitted.labels_.astype(np.int16)
            metrics = cluster_metrics(x, labels)
            np.savez_compressed(cache_npz, labels=labels)
            write_json(cache_json, metrics)
        model_version = report["model_version"] + "-" + key
    else:
        labels = data["cluster"]["labels"][algorithm]
        params, metrics, model_version = config["parameters"], config["metrics"], report["model_version"]

    label = int(labels[fit_pos])
    summary = config["summaries"].get(str(label)) if label >= 0 else None
    if custom and label >= 0:
        mask = labels == label
        values = data["profiles"][data["eligible"]][mask]
        top = [GENRES[int(j)] for j in np.argsort(values[:, :len(GENRES)].mean(axis=0))[-3:][::-1]]
        summary = {"top_genres": top, "summary": f"偏好类型：{'、'.join(top)}；群体人数 {int(mask.sum())}"}
    profile_values = data["profiles"][pos]
    top_profile = np.argsort(profile_values[:len(GENRES)])[-3:][::-1]
    res_obj = {
        "cluster_id": label,
        "is_noise": label == -1,
        "summary": summary["summary"] if summary else "DBSCAN 离群噪声点，无稳定群体摘要",
        "top_genres": summary["top_genres"] if summary else [],
        "profile": {"training_rating_count": int(data["counts"][pos]), "top_genres": [GENRES[int(j)] for j in top_profile]},
    }
    res_obj["display_name"] = cluster_display_name(res_obj)
    return {
        "status": "SUCCESS",
        "algorithm": algorithm,
        "user_id": user_id,
        "result": res_obj,
        "parameters": params,
        "metrics": metrics,
        "limitations": "群体来自训练期偏好的无监督划分，无真实群体标签。",
        **_meta(report),
        "model_version": model_version,
    }


def _dynamic_reduction(algorithm, dimensions, threshold, report, data, clustering_algorithm, n_clusters, eps, min_samples):
    cluster_data = data["cluster"]
    scaler = cluster_data["scaler"]
    x = (cluster_data["x"] + scaler.mean_ / scaler.scale_).astype(np.float32)
    maximum = x.shape[1]
    if dimensions is not None and not 2 <= dimensions <= maximum:
        return {"status": "INVALID_PARAMETER", "algorithm": algorithm, "reason": f"目标维数须在 2 到 {maximum} 之间"}
    if threshold is not None and not 0 < threshold <= 1:
        return {"status": "INVALID_PARAMETER", "algorithm": algorithm, "reason": "信息保留率阈值须在 0 到 1 之间"}
    if dimensions is not None and threshold is not None:
        return {"status": "INVALID_PARAMETER", "algorithm": algorithm, "reason": "目标维数与信息保留阈值请只指定一项"}
    if clustering_algorithm not in ("kmeans", "dbscan"):
        return {"status": "INVALID_PARAMETER", "algorithm": algorithm, "reason": "对照聚类算法须为 kmeans 或 dbscan"}

    base = report["clustering"][clustering_algorithm]["parameters"]
    compare_params = (
        {"n_clusters": n_clusters or base["n_clusters"]}
        if clustering_algorithm == "kmeans"
        else {
            "eps": eps if eps is not None else base["eps"],
            "min_samples": min_samples if min_samples is not None else base["min_samples"],
        }
    )
    params = {"dimensions": dimensions, "threshold": threshold, "clustering_algorithm": clustering_algorithm, "clustering_parameters": compare_params}
    key = hashlib.sha256((report["model_version"] + algorithm + json.dumps(params, sort_keys=True)).encode()).hexdigest()[:12]
    cache_dir = analytics_dir() / "cache" / "reductions"
    cache_dir.mkdir(parents=True, exist_ok=True)
    json_path, coords_path, model_path = (cache_dir / f"{key}.{ext}" for ext in ("json", "npz", "joblib"))
    if json_path.is_file() and coords_path.is_file() and model_path.is_file():
        return read_json(json_path)

    ctor = PCA if algorithm == "pca" else TruncatedSVD
    if threshold is not None:
        trial = ctor(n_components=maximum, random_state=42).fit(x)
        acc = np.cumsum(trial.explained_variance_ratio_)
        if acc[-1] + 1e-8 < threshold:
            return {"status": "INVALID_PARAMETER", "algorithm": algorithm, "reason": f"该算法最高信息保留率为 {float(acc[-1]):.5f}"}
        dimensions = max(2, int(np.searchsorted(acc, threshold) + 1))
    dimensions = dimensions or 2
    started = time.perf_counter()
    model = ctor(n_components=dimensions, random_state=42)
    coords = model.fit_transform(x).astype(np.float32)
    fit_seconds = rounded(time.perf_counter() - started)
    reconstructed = model.inverse_transform(coords)

    default_compare = all(compare_params[k] == base[k] for k in compare_params)
    original = (
        cluster_data["labels"][clustering_algorithm]
        if default_compare
        else (KMeans(n_clusters=compare_params["n_clusters"], n_init=10, random_state=42) if clustering_algorithm == "kmeans" else DBSCAN(**compare_params)).fit(cluster_data["x"]).labels_
    )
    fitted = (KMeans(n_clusters=compare_params["n_clusters"], n_init=10, random_state=42) if clustering_algorithm == "kmeans" else DBSCAN(**compare_params)).fit(coords)
    comparison = {
        "before": cluster_metrics(x, original),
        "after": cluster_metrics(coords, fitted.labels_),
        "ari": rounded(adjusted_rand_score(original, fitted.labels_)),
        "nmi": rounded(normalized_mutual_info_score(original, fitted.labels_)),
    }
    joblib.dump(model, model_path)
    np.savez_compressed(coords_path, coordinates=coords, labels=original)
    result = {
        "status": "SUCCESS",
        "artifact_key": key,
        "model_version": report["model_version"] + "-" + key,
        "original_dimensions": int(x.shape[1]),
        "reduced_dimensions": dimensions,
        "explained_variance": rounded(np.sum(model.explained_variance_ratio_)),
        "reconstruction_rmse": rounded(np.sqrt(np.mean((x - reconstructed) ** 2))),
        "clustering_comparison": comparison,
        "comparison_algorithm": clustering_algorithm,
        "comparison_parameters": compare_params,
        "parameters": {"n_components": dimensions, "information_threshold": threshold},
        "resource_usage": {
            "fit_seconds": fit_seconds,
            "input_bytes": int(x.nbytes),
            "coordinate_bytes": int(coords.nbytes),
            "model_bytes": model_path.stat().st_size,
        },
    }
    write_json(json_path, result)
    return result


def reduction(
    algorithm: str,
    user_ids: list[int] | None = None,
    dimensions: int | None = None,
    threshold: float | None = None,
    clustering_algorithm: str = "kmeans",
    n_clusters: int | None = None,
    eps: float | None = None,
    min_samples: int | None = None,
) -> dict[str, Any]:
    report, data = load_artifacts()
    if algorithm not in report["reduction"]:
        return {"status": "INVALID_PARAMETER", "algorithm": algorithm, "reason": "未登记的降维算法"}
    ids = data["cluster"]["ids"]
    if user_ids is not None:
        unknown = sorted(set(user_ids) - set(ids))
        if unknown:
            return {"status": "INSUFFICIENT_HISTORY", "algorithm": algorithm, "reason": f"用户 {unknown} 不存在或训练期评分不足 20 条"}
    custom = (
        (dimensions is not None and dimensions != 2)
        or threshold is not None
        or clustering_algorithm != "kmeans"
        or n_clusters is not None
        or eps is not None
        or min_samples is not None
    )
    if custom:
        config = _dynamic_reduction(algorithm, dimensions, threshold, report, data, clustering_algorithm, n_clusters, eps, min_samples)
        if config["status"] != "SUCCESS":
            return config
    else:
        config = report["reduction"][algorithm]
    return {
        "status": "SUCCESS",
        "algorithm": algorithm,
        "artifact_key": config.get("artifact_key"),
        "result": {
            "user_count": int(len(user_ids) if user_ids is not None else len(ids)),
            "original_dimensions": config["original_dimensions"],
            "reduced_dimensions": config["reduced_dimensions"],
            "explained_variance": config["explained_variance"],
            "reconstruction_rmse": config["reconstruction_rmse"],
            "clustering_comparison": config["clustering_comparison"],
            "comparison_algorithm": config.get("comparison_algorithm", "kmeans"),
            "comparison_parameters": config.get("comparison_parameters", report["clustering"]["kmeans"]["parameters"]),
        },
        "parameters": config["parameters"],
        "resource_usage": config["resource_usage"],
        "limitations": "二维散点图展示前两个坐标方向；ARI/NMI 仅衡量压缩前后聚类的一致性。",
        **_meta(report),
        "model_version": config.get("model_version", report["model_version"]),
    }


def reduction_scatter_data(
    algorithm: str,
    artifact_key: str | None = None,
    requested_user_ids: list[int] | None = None,
    max_points: int = 1600,
) -> dict[str, Any]:
    report, data = load_artifacts()
    saved = np.load(analytics_dir() / "cache" / "reductions" / f"{artifact_key}.npz") if artifact_key else None
    xy = saved["coordinates"] if saved is not None else data["coordinates"][algorithm]
    labels = saved["labels"] if saved is not None else data["cluster"]["labels"]["kmeans"]
    ids = data["cluster"]["ids"]
    if not len(xy):
        raise ServiceUnavailable("DATA_UNAVAILABLE", "没有可绘制的用户坐标")

    chosen = np.linspace(0, len(xy) - 1, min(len(xy), max_points), dtype=int)
    points = [
        [round(float(xy[i, 0]), 4), round(float(xy[i, 1]), 4), int(labels[i]), int(ids[i])]
        for i in chosen
    ]
    highlights = []
    if requested_user_ids:
        req_set = set(requested_user_ids)
        for idx in np.flatnonzero(np.isin(ids, list(req_set))):
            highlights.append({
                "user_id": int(ids[idx]),
                "x": round(float(xy[idx, 0]), 4),
                "y": round(float(xy[idx, 1]), 4),
                "label": int(labels[idx]),
            })

    summaries = report["clustering"]["kmeans"].get("summaries") or {}
    groups = []
    for gid in sorted(set(int(v) for v in labels)):
        mask = labels == gid
        info = summaries.get(str(gid)) or {}
        top_g = [GENRE_ZH.get(g, g) for g in (info.get("top_genres") or [])]
        groups.append({
            "id": gid,
            "count": int(mask.sum()),
            "label": "离群噪声" if gid == -1 else f"群体 {gid}",
            "top_genres": top_g,
        })
    return {
        "status": "SUCCESS",
        "algorithm": algorithm,
        "total_users": int(len(ids)),
        "points": points,
        "highlights": highlights,
        "groups": groups,
    }


def clustering_viz_data(
    algorithm: str,
    user_ids: list[int] | None = None,
    max_points: int = 1400,
) -> dict[str, Any]:
    report, data = load_artifacts()
    if algorithm not in report["clustering"]:
        raise ServiceUnavailable("INVALID_PARAMETER", "未登记的聚类算法")
    xy = data["coordinates"]["pca"]
    labels = data["cluster"]["labels"][algorithm]
    ids = data["cluster"]["ids"]
    summaries = report["clustering"][algorithm].get("summaries") or {}

    chosen = np.linspace(0, len(xy) - 1, min(len(xy), max_points), dtype=int)
    points = [
        [round(float(xy[i, 0]), 4), round(float(xy[i, 1]), 4), int(labels[i]), int(ids[i])]
        for i in chosen
    ]
    groups = []
    for gid in sorted(set(int(v) for v in labels)):
        mask = labels == gid
        info = summaries.get(str(gid)) or {}
        top_g = [GENRE_ZH.get(g, g) for g in (info.get("top_genres") or [])]
        groups.append({
            "id": gid,
            "count": int(mask.sum()),
            "mean_rating": info.get("mean_rating"),
            "label": "离群噪声" if gid == -1 else f"群体 {gid}",
            "top_genres": top_g,
        })

    highlights = []
    user_profiles = []
    if user_ids:
        all_ids = data["profile_ids"]
        for uid in user_ids[:12]:
            fit_matches = np.flatnonzero(ids == uid)
            if len(fit_matches):
                fidx = int(fit_matches[0])
                highlights.append({
                    "user_id": int(uid),
                    "x": round(float(xy[fidx, 0]), 4),
                    "y": round(float(xy[fidx, 1]), 4),
                    "label": int(labels[fidx]),
                })
            prof_matches = np.flatnonzero(all_ids == uid)
            if len(prof_matches):
                pidx = int(prof_matches[0])
                vec = data["profiles"][pidx, :len(GENRES)]
                ranked = np.argsort(vec)[::-1]
                axes = [
                    {"genre": GENRES[int(j)], "label": GENRE_ZH.get(GENRES[int(j)], GENRES[int(j)]), "score": round(float(vec[j]), 4)}
                    for j in ranked[:8]
                ]
                user_profiles.append({
                    "user_id": int(uid),
                    "rating_count": int(data["counts"][pidx]),
                    "axes": axes,
                })

    return {
        "status": "SUCCESS",
        "algorithm": algorithm,
        "total_users": int(len(ids)),
        "points": points,
        "highlights": highlights,
        "groups": groups,
        "user_profiles": user_profiles,
        "metrics": report["clustering"][algorithm]["metrics"],
    }


def render_reduction_svg(algorithm: str, artifact_key: str | None = None, requested_user_ids: list[int] | None = None) -> str:
    _, data = load_artifacts()
    saved = np.load(analytics_dir() / "cache" / "reductions" / f"{artifact_key}.npz") if artifact_key else None
    xy = saved["coordinates"] if saved is not None else data["coordinates"][algorithm]
    labels = saved["labels"] if saved is not None else data["cluster"]["labels"]["kmeans"]
    if requested_user_ids:
        mask = np.isin(data["cluster"]["ids"], requested_user_ids)
        xy, labels = xy[mask], labels[mask]
    if not len(xy):
        raise ServiceUnavailable("DATA_UNAVAILABLE", "没有可绘制的用户坐标")
    chosen = np.linspace(0, len(xy) - 1, min(len(xy), 2400), dtype=int)
    sample = xy[chosen]
    low, high = sample.min(axis=0), sample.max(axis=0)
    scaled = (sample - low) / np.maximum(high - low, 1e-6)
    palette = (
        "#2558d4", "#0f8b75", "#c26d18", "#7c4aa6", "#5e7d19",
        "#0b7da4", "#bf435b", "#8a5a36", "#4c51bf", "#25855a",
    )

    def color_for(label: int) -> str:
        val = int(label)
        if val == -1:
            return "#64748b"
        return palette[val] if val < len(palette) else f"hsl({round(val * 137.508) % 360} 58% 45%)"

    circles = "".join(
        f'<circle cx="{28 + p[0] * 644:.1f}" cy="{276 - p[1] * 246:.1f}" r="2.6" '
        f'fill="{color_for(labels[i])}" fill-opacity="0.68"/>'
        for p, i in zip(scaled, chosen)
    )
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="700" height="304" viewBox="0 0 700 304">'
        '<rect width="700" height="304" fill="#ffffff"/>'
        '<line x1="28" y1="276" x2="672" y2="276" stroke="#e2e7ef" stroke-width="1"/>'
        '<line x1="28" y1="30" x2="28" y2="276" stroke="#e2e7ef" stroke-width="1"/>'
        f"{circles}</svg>"
    )


def main() -> None:
    report = train_all()
    print(
        json.dumps(
            {
                "model_version": report["model_version"],
                "counts": report["counts"],
                "classification_test": {k: v["test_metrics"] for k, v in report["classification"].items()},
                "clustering": {k: v["metrics"] for k, v in report["clustering"].items()},
                "reduction": {k: v["explained_variance"] for k, v in report["reduction"].items()},
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
