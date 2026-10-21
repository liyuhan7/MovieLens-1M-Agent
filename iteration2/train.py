"""Train and register the six iteration-two algorithms from the fresh Hadoop output."""
import hashlib
import json
import pickle
import re
import time
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.cluster import DBSCAN, KMeans
from sklearn.decomposition import PCA, TruncatedSVD
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (accuracy_score, adjusted_rand_score, f1_score,
                             log_loss, normalized_mutual_info_score, roc_auc_score,
                             silhouette_score)
from sklearn.preprocessing import StandardScaler
from sklearn.tree import DecisionTreeClassifier

HERE = Path(__file__).resolve().parent
SOURCE = HERE / "source"
OUTPUT = HERE / "artifacts"
T1 = 1009843200
T2 = 1025481600
GENRES = ("Action", "Adventure", "Animation", "Children's", "Comedy", "Crime",
          "Documentary", "Drama", "Fantasy", "Film-Noir", "Horror", "Musical",
          "Mystery", "Romance", "Sci-Fi", "Thriller", "War", "Western")


def rounded(value):
    return round(float(value), 5)


def classification_metrics(y, p):
    p = np.asarray(p)
    return {"accuracy": rounded(accuracy_score(y, p >= .5)),
            "f1": rounded(f1_score(y, p >= .5)),
            "roc_auc": rounded(roc_auc_score(y, p)),
            "log_loss": rounded(log_loss(y, p))}


def silhouette(x, labels):
    labels = np.asarray(labels)
    usable = labels >= 0
    unique = np.unique(labels[usable])
    if len(unique) < 2 or usable.sum() < len(unique) + 2:
        return None
    selected = np.flatnonzero(usable)
    if len(selected) > 1200:
        selected = np.random.default_rng(42).choice(selected, 1200, replace=False)
    return rounded(silhouette_score(x[selected], labels[selected]))


def cluster_metrics(x, labels):
    labels = np.asarray(labels)
    return {"silhouette": silhouette(x, labels),
            "cluster_count": int(len(set(labels) - {-1})),
            "noise_ratio": rounded(np.mean(labels == -1))}


def load_source():
    path = SOURCE / "iteration1-report.json"
    if not path.is_file():
        raise RuntimeError("数据不可用：缺少本次 Hadoop 清洗报告")
    report = json.loads(path.read_text(encoding="utf-8"))
    required = {"ratings": 4, "users": 5, "movies": 3}
    tables = {}
    names = {"ratings": ["user_id", "movie_id", "rating", "timestamp"],
             "users": ["user_id", "gender", "age", "occupation", "zip"],
             "movies": ["movie_id", "title", "genres"]}
    for name, fields in required.items():
        file = SOURCE / f"{name}.dat"
        if not file.is_file():
            raise RuntimeError(f"数据不可用：缺少 Hadoop 清洗文件 {file.name}")
        expected_hash = report.get("cleaned_sha256", {}).get(name)
        if not expected_hash or hashlib.sha256(file.read_bytes()).hexdigest() != expected_hash:
            raise RuntimeError(f"数据版本不一致：{file.name} 的 SHA-256 与清洗报告不符")
        tables[name] = pd.read_csv(file, sep="::", names=names[name], engine="python",
                                   encoding="utf-8", dtype={"zip": str} if name == "users" else None)
        if len(tables[name].columns) != fields:
            raise RuntimeError(f"数据不可用：{name} 字段数错误")
        expected = report["row_change"][name]["clean"]
        if len(tables[name]) != expected:
            raise RuntimeError(f"数据版本不一致：{name} 实际 {len(tables[name])} 行，报告 {expected} 行")
    split = report["split"]
    if not (split["t1"].startswith("2002-01-01") and split["t2"].startswith("2002-07-01")):
        raise RuntimeError("数据版本不一致：T1/T2 与迭代一契约不符")
    ratings = tables["ratings"]
    if len(ratings) < 900000:
        raise RuntimeError("数据不可用：本次 Hadoop 清洗后有效评分不足 90 万条")
    if (int((ratings.timestamp <= T1).sum()) != split["train"] or
        int(((ratings.timestamp > T1) & (ratings.timestamp <= T2)).sum()) != split["valid"] or
        int((ratings.timestamp > T2).sum()) != split["test"]):
        raise RuntimeError("数据版本不一致：时间切分计数与 Hadoop 报告不符")
    return report, tables


def movie_features(movies):
    g = np.zeros((len(movies), len(GENRES)), dtype=np.float32)
    for i, value in enumerate(movies.genres.fillna("")):
        for genre in str(value).split("|"):
            if genre in GENRES:
                g[i, GENRES.index(genre)] = 1
    year = movies.title.str.extract(r"\((\d{4})\)\s*$", expand=False).astype(float).fillna(1980)
    return np.column_stack([((year.to_numpy() - 1980) / 30).astype(np.float32), g])


def event_features(rows, users, movies, stats=None):
    r = rows.copy()
    if stats is None:
        for key, prefix in (("user_id", "u"), ("movie_id", "m")):
            group = r.groupby(key, sort=False).rating
            r[prefix + "_n"] = group.cumcount()
            r[prefix + "_mean"] = (group.cumsum() - r.rating).div(
                r[prefix + "_n"].replace(0, np.nan)).fillna(3.5)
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
        r.m_mean.to_numpy(dtype=np.float32) / 5])
    return np.column_stack([numeric, mx]).astype(np.float32)


def train_classification(ratings, users, movies):
    train = ratings[ratings.timestamp <= T1].sort_values(
        ["timestamp", "user_id", "movie_id"], kind="stable").reset_index(drop=True)
    valid = ratings[(ratings.timestamp > T1) & (ratings.timestamp <= T2)]
    test = ratings[ratings.timestamp > T2]
    stats = {"u": train.groupby("user_id").rating.agg(["count", "mean"]),
             "m": train.groupby("movie_id").rating.agg(["count", "mean"])}
    xtrain = event_features(train, users, movies)
    xvalid = event_features(valid, users, movies, stats)
    xtest = event_features(test, users, movies, stats)
    ytrain, yvalid, ytest = [(frame.rating >= 4).to_numpy(dtype=np.int8)
                             for frame in (train, valid, test)]
    scaler = StandardScaler().fit(xtrain)
    a, b, c = [scaler.transform(x).astype(np.float32) for x in (xtrain, xvalid, xtest)]
    configurations = {
        "logistic_regression": [("C=0.1", LogisticRegression(C=.1, max_iter=200)),
                                ("C=1", LogisticRegression(C=1, max_iter=200))],
        "decision_tree": [("depth=6", DecisionTreeClassifier(max_depth=6, min_samples_leaf=200, random_state=42)),
                          ("depth=10", DecisionTreeClassifier(max_depth=10, min_samples_leaf=200, random_state=42))]}
    models, results = {}, {}
    for name, variants in configurations.items():
        candidates = []
        for label, model in variants:
            started = time.perf_counter()
            model.fit(a, ytrain)
            metrics = classification_metrics(yvalid, model.predict_proba(b)[:, 1])
            candidates.append((metrics["roc_auc"], label, model, metrics, time.perf_counter() - started))
        _, label, chosen, valid_metrics, elapsed = max(candidates, key=lambda item: item[0])
        models[name] = {"model": chosen, "scaler": scaler}
        results[name] = {"parameters": chosen.get_params(), "selected": label,
                         "validation_metrics": valid_metrics,
                         "test_metrics": classification_metrics(ytest, chosen.predict_proba(c)[:, 1]),
                         "fit_seconds": rounded(elapsed),
                         "candidates": {item[1]: item[3] for item in candidates}}
    return models, results, stats, train


def build_profiles(train, users, movies):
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
    for j in range(len(GENRES)):
        present = genre_rows[movie_index, j]
        np.add.at(genre_totals[:, j], index, present * train.rating.to_numpy(dtype=np.float32))
        np.add.at(genre_counts[:, j], index, present)
    preferences = np.divide(genre_totals, genre_counts, out=np.zeros_like(genre_totals),
                            where=genre_counts > 0) / 5
    spread = train.groupby("user_id").rating.std().reindex(ids).fillna(0).to_numpy(dtype=np.float32)
    profile = np.column_stack([preferences, np.log1p(counts) / 8, mean / 5, spread / 2])
    eligible = counts >= 20
    return ids, profile.astype(np.float32), eligible, counts, mean


def train_clustering(ids, profile, eligible, counts, mean, valid, movies):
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
        group_profiles = {group: fit_x[labels == group, :len(GENRES)].mean(axis=0)
                          for group in groups}
        preferences = np.array([group_profiles.get(label, global_preference)
                                for label in labels[valid_users]], dtype=np.float32)
        predicted = (preferences * movie_genres).sum(axis=1) / genre_counts
        return rounded(np.mean((predicted - actual) ** 2))

    selections = []
    for k in (4, 6, 8):
        model = KMeans(n_clusters=k, random_state=42, n_init=10).fit(x)
        score = silhouette(x, model.labels_)
        selections.append((validation_error(model.labels_), k, model, score))
    _, k, km, _ = min(selections, key=lambda item: item[0])
    db_choices = []
    for eps in (2.5, 3.5, 4.5):
        model = DBSCAN(eps=eps, min_samples=12).fit(x)
        metrics = cluster_metrics(x, model.labels_)
        db_choices.append((validation_error(model.labels_), eps, model, metrics))
    _, eps, db, db_metrics = min(db_choices, key=lambda item: item[0])
    labels = {"kmeans": km.labels_.astype(np.int16), "dbscan": db.labels_.astype(np.int16)}
    summaries = {}
    for name, assigned in labels.items():
        groups = {}
        for group in sorted(set(assigned) - {-1}):
            mask = assigned == group
            preferences = fit_x[mask, :len(GENRES)].mean(axis=0)
            top = [GENRES[j] for j in np.argsort(preferences)[-3:][::-1]]
            groups[str(int(group))] = {"user_count": int(mask.sum()),
                                       "mean_rating": rounded(mean[eligible][mask].mean()),
                                       "top_genres": top,
                                       "summary": f"偏好类型：{'、'.join(top)}；群体人数 {int(mask.sum())}"}
        summaries[name] = groups
    results = {
        "kmeans": {"parameters": {"n_clusters": k, "random_state": 42, "n_init": 10},
                   "metrics": cluster_metrics(x, km.labels_),
                   "validation_selection": {str(item[1]): item[0] for item in selections},
                   "training_silhouette": {str(item[1]): item[3] for item in selections},
                   "summaries": summaries["kmeans"]},
        "dbscan": {"parameters": {"eps": eps, "min_samples": 12},
                   "metrics": db_metrics,
                   "validation_selection": {str(item[1]): item[0] for item in db_choices},
                   "training_metrics": {str(item[1]): item[3] for item in db_choices},
                   "summaries": summaries["dbscan"]}}
    return {"ids": fit_ids, "x": x, "scaler": scaler, "labels": labels}, results


def train_reduction(cluster_data):
    # Both algorithms see the same variance-scaled, uncentered profile matrix.
    # PCA centers internally; TruncatedSVD does not, so the comparison is real.
    scaler = cluster_data["scaler"]
    x = (cluster_data["x"] + scaler.mean_ / scaler.scale_).astype(np.float32)
    original = cluster_data["labels"]["kmeans"]
    k = len(set(original))
    models, coordinates, results = {}, {}, {}
    for name, model in (("pca", PCA(n_components=2, random_state=42)),
                        ("truncated_svd", TruncatedSVD(n_components=2, random_state=42))):
        started = time.perf_counter()
        reduced = model.fit_transform(x).astype(np.float32)
        reconstructed = model.inverse_transform(reduced)
        seconds = time.perf_counter() - started
        fitted = KMeans(n_clusters=k, n_init=10, random_state=42).fit(reduced)
        models[name] = model
        coordinates[name] = reduced
        results[name] = {"original_dimensions": int(x.shape[1]), "reduced_dimensions": 2,
                         "explained_variance": rounded(np.sum(model.explained_variance_ratio_)),
                         "reconstruction_rmse": rounded(np.sqrt(np.mean((x - reconstructed) ** 2))),
                         "parameters": model.get_params(),
                         "resource_usage": {"fit_seconds": rounded(seconds),
                                            "input_bytes": int(x.nbytes),
                                            "coordinate_bytes": int(reduced.nbytes),
                                            "model_bytes": len(pickle.dumps(model))},
                         "clustering_comparison": {
                             "before": cluster_metrics(x, original),
                             "after": cluster_metrics(reduced, fitted.labels_),
                             "ari": rounded(adjusted_rand_score(original, fitted.labels_)),
                             "nmi": rounded(normalized_mutual_info_score(original, fitted.labels_))}}
    return models, coordinates, results


def main():
    started = time.perf_counter()
    source_report, data = load_source()
    OUTPUT.mkdir(exist_ok=True)
    ratings, users, movies = (data[name] for name in ("ratings", "users", "movies"))
    print("训练分类模型...", flush=True)
    models, classification, stats, train = train_classification(ratings, users, movies)
    print("构建训练期用户画像并聚类...", flush=True)
    ids, profile, eligible, counts, mean = build_profiles(train, users, movies)
    valid = ratings[(ratings.timestamp > T1) & (ratings.timestamp <= T2)]
    cluster_data, clustering = train_clustering(ids, profile, eligible, counts, mean, valid, movies)
    print("降维及聚类对照...", flush=True)
    reducers, coordinates, reduction = train_reduction(cluster_data)
    version = "iter2-" + hashlib.sha256((source_report["output_data_version"] +
        "".join(source_report["cleaned_sha256"][t] for t in ("ratings", "users", "movies")) +
        hashlib.sha256(Path(__file__).read_bytes()).hexdigest()).encode()).hexdigest()[:12]
    joblib.dump({"classification": models, "stats": stats, "users": users,
                 "movies": movies, "cluster": cluster_data, "profiles": profile,
                 "profile_ids": ids, "eligible": eligible, "counts": counts,
                 "reducers": reducers, "coordinates": coordinates}, OUTPUT / "models.joblib", compress=3)
    report = {"status": "SUCCESS", "model_version": version,
              "source_run_id": source_report["run_id"],
              "input_data_version": source_report["output_data_version"],
              "rule_version": source_report["rule_version"],
              "metric_version": source_report["metric_version"],
              "split": source_report["split"],
              "classification": classification, "clustering": clustering,
              "reduction": reduction,
              "counts": {"train": int(len(train)), "valid": int(((ratings.timestamp > T1) & (ratings.timestamp <= T2)).sum()),
                         "test": int((ratings.timestamp > T2).sum()),
                         "profile_users": int(eligible.sum())},
              "total_seconds": rounded(time.perf_counter() - started),
              "limitations": ["预测以发生评分为条件，不能预测是否会观看或评分。",
                              "分类测试集仅用于最终评价；未知用户或电影无法预测。",
                              "用户画像仅使用 T1 前评分；历史少于 20 条不分群。",
                              "聚类无真实群体标签，轮廓系数仅衡量几何分离度。",
                              "二维坐标仅展示训练期画像；信息保留率不能代表语义完整。"]}
    (OUTPUT / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"model_version": version, "counts": report["counts"],
                      "classification_test": {k: v["test_metrics"] for k, v in classification.items()},
                      "clustering": {k: v["metrics"] for k, v in clustering.items()},
                      "reduction": {k: v["explained_variance"] for k, v in reduction.items()}},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
