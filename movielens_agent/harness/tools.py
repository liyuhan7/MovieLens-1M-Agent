"""Single-genre PCA & K-Means analytics tools and unified Standard/PTC tool declarations."""
from __future__ import annotations

import pickle
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import numpy as np
from sklearn.cluster import KMeans
from sklearn.decomposition import PCA
from sklearn.metrics import pairwise_distances, silhouette_samples, silhouette_score

from movielens_agent import analytics, cleaning, graph_tools
from movielens_agent.harness import BATCH_GENRES
from movielens_agent.harness.dataset import (
    GENRES_SORTED,
    SharedDataset,
    build_or_load_shared_dataset,
    equidistant_sample_indices,
    select_genre_splits,
)
from movielens_agent.provenance import write_json

PCA_CANDIDATE_DIMS: tuple[int, ...] = (2, 4, 6, 8, 10, 12)
PCA_TOP_K = 10
PCA_THRESHOLD = 0.80
PCA_FALLBACK_RETENTION_THRESHOLD = 8

KMEANS_CANDIDATE_KS: tuple[int, ...] = (2, 3, 4, 5, 6)
KMEANS_TIE_TOL = 1e-12
KMEANS_PARAMS: dict[str, Any] = {
    "init": "k-means++",
    "random_state": 42,
    "n_init": 20,
    "max_iter": 300,
    "tol": 1e-4,
    "algorithm": "lloyd",
}


def _r(value: float, digits: int = 6) -> float:
    return round(float(value), digits)


def _top_k_neighbors(
    query_x: np.ndarray,
    ref_x: np.ndarray,
    ref_ids: np.ndarray,
    k: int = PCA_TOP_K,
) -> np.ndarray:
    """Return (len(query_x), k) int32 neighbor user_ids ordered by (euclidean_dist asc, user_id asc)."""
    dists = pairwise_distances(query_x, ref_x, metric="euclidean")
    out = np.empty((len(query_x), k), dtype=np.int32)
    for i in range(len(query_x)):
        order = np.lexsort((ref_ids, dists[i]))[:k]
        out[i] = ref_ids[order]
    return out


def _retention_counts(orig_neighbors: np.ndarray, reduced_neighbors: np.ndarray) -> np.ndarray:
    counts = np.empty(len(orig_neighbors), dtype=np.int32)
    for i in range(len(orig_neighbors)):
        counts[i] = len(set(orig_neighbors[i].tolist()) & set(reduced_neighbors[i].tolist()))
    return counts


def evaluate_genre_pca(
    genre: str,
    *,
    artifact_dir: Path | None = None,
    dataset: SharedDataset | None = None,
) -> dict[str, Any]:
    """Evaluate single-genre PCA compression, top-10 neighbor retention, and 32-user inspection."""
    ds = dataset or build_or_load_shared_dataset()
    if genre not in GENRES_SORTED:
        return {"status": "FAILED", "genre": genre, "reason": f"非法电影类型：{genre}"}

    splits = select_genre_splits(ds, genre)
    fit_ids, fit_x = splits["fit"]
    valid_ids, valid_x = splits["valid"]
    test_ids, test_x = splits["test"]

    split_counts = {
        "fit": int(len(fit_ids)),
        "valid": int(len(valid_ids)),
        "test": int(len(test_ids)),
    }

    if len(fit_ids) < PCA_TOP_K or len(valid_ids) == 0 or len(test_ids) == 0:
        report: dict[str, Any] = {
            "status": "FAILED",
            "genre": genre,
            "split_counts": split_counts,
            "reason": (
                f"样本不足以完成降维验收（fit={len(fit_ids)}, valid={len(valid_ids)}, "
                f"test={len(test_ids)}；拟合集至少需 {PCA_TOP_K} 人且验证/测试集非空）"
            ),
            "manifest_path": str(ds.manifest_path),
        }
        if artifact_dir is not None:
            out_path = artifact_dir / "pca" / f"{genre}.json"
            write_json(out_path, report)
            report["artifact_path"] = str(out_path)
        return report

    orig_valid_top10 = _top_k_neighbors(valid_x, fit_x, fit_ids, k=PCA_TOP_K)
    orig_test_top10 = _top_k_neighbors(test_x, fit_x, fit_ids, k=PCA_TOP_K)

    max_possible_dim = min(fit_x.shape[0], fit_x.shape[1])
    candidates: list[dict[str, Any]] = []
    fitted_models: dict[int, tuple[PCA, np.ndarray]] = {}

    for dim in PCA_CANDIDATE_DIMS:
        if dim > max_possible_dim:
            candidates.append({
                "dim": dim,
                "valid": False,
                "reason": f"候选维数 {dim} 超过最大可用秩 {max_possible_dim}",
            })
            continue
        pca = PCA(n_components=dim, svd_solver="full")
        fit_red = pca.fit_transform(fit_x)
        valid_red = pca.transform(valid_x)
        valid_recon = pca.inverse_transform(valid_red)

        red_valid_top10 = _top_k_neighbors(valid_red, fit_red, fit_ids, k=PCA_TOP_K)
        val_ret_counts = _retention_counts(orig_valid_top10, red_valid_top10)
        val_retention = float(np.mean(val_ret_counts / PCA_TOP_K))
        cum_var = float(np.sum(pca.explained_variance_ratio_))
        val_rmse = float(np.sqrt(np.mean((valid_x - valid_recon) ** 2)))
        meets_target = cum_var >= PCA_THRESHOLD and val_retention >= PCA_THRESHOLD

        fitted_models[dim] = (pca, fit_red)
        candidates.append({
            "dim": dim,
            "valid": True,
            "cumulative_explained_variance_ratio": _r(cum_var),
            "valid_retention": _r(val_retention),
            "valid_rmse": _r(val_rmse),
            "meets_threshold": bool(meets_target),
        })

    qualifying = [c for c in candidates if c.get("valid") and c.get("meets_threshold")]
    if qualifying:
        recommended_dim = int(min(c["dim"] for c in qualifying))
        chosen_pca, fit_red = fitted_models[recommended_dim]
        test_red = chosen_pca.transform(test_x)
        test_recon = chosen_pca.inverse_transform(test_red)
        red_test_top10 = _top_k_neighbors(test_red, fit_red, fit_ids, k=PCA_TOP_K)
        test_rmse = float(np.sqrt(np.mean((test_x - test_recon) ** 2)))
        selected_cum_var = float(np.sum(chosen_pca.explained_variance_ratio_))
    else:
        recommended_dim = 18
        red_test_top10 = orig_test_top10.copy()
        test_rmse = 0.0
        selected_cum_var = 1.0

    test_ret_counts = _retention_counts(orig_test_top10, red_test_top10)
    test_retention = float(np.mean(test_ret_counts / PCA_TOP_K))
    acceptance_status = "通过" if test_retention >= PCA_THRESHOLD else "需复核"
    compression_ratio = 1.0 - (recommended_dim / 18.0)

    sample_idx = equidistant_sample_indices(len(test_ids), max_samples=32)
    sample_records: list[dict[str, Any]] = []
    for idx in sample_idx:
        retained = int(test_ret_counts[idx])
        sample_records.append({
            "user_id": int(test_ids[idx]),
            "retained_count": retained,
            "retention_rate": _r(retained / PCA_TOP_K, 4),
            "fallback_candidate": bool(retained < PCA_FALLBACK_RETENTION_THRESHOLD),
            "original_top10": [int(x) for x in orig_test_top10[idx].tolist()],
            "reduced_top10": [int(x) for x in red_test_top10[idx].tolist()],
        })

    fallback_candidates = [rec for rec in sample_records if rec["fallback_candidate"]]
    worst_rec = min(sample_records, key=lambda rec: (rec["retained_count"], rec["user_id"]))
    sample_mean_retention = float(np.mean([r["retained_count"] / PCA_TOP_K for r in sample_records]))

    report = {
        "status": "SUCCESS",
        "genre": genre,
        "split_counts": split_counts,
        "candidate_results": candidates,
        "recommended_dim": recommended_dim,
        "compression_ratio": _r(compression_ratio),
        "selected_explained_variance_ratio": _r(selected_cum_var),
        "full_test_metrics": {
            "test_retention": _r(test_retention),
            "test_rmse": _r(test_rmse),
            "acceptance_status": acceptance_status,
        },
        "sample_inspection": {
            "sampled_count": len(sample_records),
            "sample_mean_retention": _r(sample_mean_retention),
            "fallback_candidate_count": len(fallback_candidates),
            "fallback_candidate_user_ids": [r["user_id"] for r in fallback_candidates],
            "worst_user": {
                "user_id": worst_rec["user_id"],
                "retained_count": worst_rec["retained_count"],
            },
            "details": sample_records,
        },
        "manifest_path": str(ds.manifest_path),
    }

    if artifact_dir is not None:
        out_path = artifact_dir / "pca" / f"{genre}.json"
        write_json(out_path, report)
        report["artifact_path"] = str(out_path)
    return report


def evaluate_genre_kmeans(
    genre: str,
    *,
    artifact_dir: Path | None = None,
    dataset: SharedDataset | None = None,
) -> dict[str, Any]:
    """Evaluate single-genre K-Means clustering, validation selection, preference profile, and boundary audit."""
    ds = dataset or build_or_load_shared_dataset()
    if genre not in GENRES_SORTED:
        return {"status": "FAILED", "genre": genre, "reason": f"非法电影类型：{genre}"}

    splits = select_genre_splits(ds, genre)
    fit_ids, fit_x = splits["fit"]
    valid_ids, valid_x = splits["valid"]
    test_ids, test_x = splits["test"]

    split_counts = {
        "fit": int(len(fit_ids)),
        "valid": int(len(valid_ids)),
        "test": int(len(test_ids)),
    }

    if len(fit_ids) < 2 or len(valid_ids) < 3 or len(test_ids) < 3:
        report: dict[str, Any] = {
            "status": "FAILED",
            "genre": genre,
            "split_counts": split_counts,
            "reason": (
                f"样本不足以完成聚类与轮廓系数评估（fit={len(fit_ids)}, "
                f"valid={len(valid_ids)}, test={len(test_ids)}）"
            ),
            "manifest_path": str(ds.manifest_path),
        }
        if artifact_dir is not None:
            out_path = artifact_dir / "kmeans" / f"{genre}.json"
            write_json(out_path, report)
            report["artifact_path"] = str(out_path)
        return report

    candidates: list[dict[str, Any]] = []
    fitted_models: dict[int, KMeans] = {}

    for k in KMEANS_CANDIDATE_KS:
        if len(fit_ids) < k or len(valid_ids) <= k:
            candidates.append({
                "k": k,
                "valid": False,
                "reason": f"样本数不足以评估 K={k}（fit={len(fit_ids)}, valid={len(valid_ids)}）",
            })
            continue
        model = KMeans(n_clusters=k, **KMEANS_PARAMS)
        model.fit(fit_x)
        valid_labels = model.predict(valid_x)
        unique_valid = len(set(valid_labels.tolist()))
        if unique_valid < 2 or unique_valid >= len(valid_ids):
            candidates.append({
                "k": k,
                "valid": False,
                "reason": f"验证集仅分配到 {unique_valid} 个簇，无法计算轮廓系数",
            })
            continue
        val_sil = float(silhouette_score(valid_x, valid_labels, metric="euclidean"))
        fitted_models[k] = model
        candidates.append({
            "k": k,
            "valid": True,
            "valid_silhouette": _r(val_sil),
            "valid_active_clusters": int(unique_valid),
        })

    valid_candidates = [c for c in candidates if c.get("valid")]
    if not valid_candidates:
        report = {
            "status": "FAILED",
            "genre": genre,
            "split_counts": split_counts,
            "candidate_results": candidates,
            "reason": "所有候选簇数在验证集上均无有效轮廓系数",
            "manifest_path": str(ds.manifest_path),
        }
        if artifact_dir is not None:
            out_path = artifact_dir / "kmeans" / f"{genre}.json"
            write_json(out_path, report)
            report["artifact_path"] = str(out_path)
        return report

    best_score = max(c["valid_silhouette"] for c in valid_candidates)
    near_best = [c for c in valid_candidates if best_score - c["valid_silhouette"] <= KMEANS_TIE_TOL]
    chosen_cand = min(near_best, key=lambda c: c["k"])
    selected_k = int(chosen_cand["k"])
    chosen_model = fitted_models[selected_k]

    test_labels = chosen_model.predict(test_x)
    unique_test = len(set(test_labels.tolist()))
    if unique_test < 2 or unique_test >= len(test_ids):
        report = {
            "status": "FAILED",
            "genre": genre,
            "split_counts": split_counts,
            "selected_k": selected_k,
            "candidate_results": candidates,
            "reason": f"选定 K={selected_k} 后测试集仅分配到 {unique_test} 个簇，无法计算轮廓系数",
            "manifest_path": str(ds.manifest_path),
        }
        if artifact_dir is not None:
            out_path = artifact_dir / "kmeans" / f"{genre}.json"
            write_json(out_path, report)
            report["artifact_path"] = str(out_path)
        return report

    test_sil_samples = silhouette_samples(test_x, test_labels, metric="euclidean")
    test_sil_mean = float(np.mean(test_sil_samples))
    centers = chosen_model.cluster_centers_
    assigned_centers = centers[test_labels]
    sq_dists = np.sum((test_x - assigned_centers) ** 2, axis=1)
    euclid_dists = np.sqrt(sq_dists)
    mean_sq_centroid_dist = float(np.mean(sq_dists))

    cluster_profiles: list[dict[str, Any]] = []
    n_test = len(test_ids)
    fit_labels = chosen_model.labels_
    for cid in range(selected_k):
        test_cnt = int(np.sum(test_labels == cid))
        fit_cnt = int(np.sum(fit_labels == cid))
        center = centers[cid]
        top_order = sorted(range(len(GENRES_SORTED)), key=lambda j: (-float(center[j]), GENRES_SORTED[j]))[:3]
        top_prefs = [
            {"genre": GENRES_SORTED[j], "weight": _r(float(center[j]))}
            for j in top_order
        ]
        cluster_profiles.append({
            "cluster_id": cid,
            "fit_count": fit_cnt,
            "test_count": test_cnt,
            "test_ratio": _r(test_cnt / n_test),
            "top3_preferences": top_prefs,
        })

    sample_idx = equidistant_sample_indices(n_test, max_samples=32)
    sample_records: list[dict[str, Any]] = []
    for idx in sample_idx:
        sil_val = float(test_sil_samples[idx])
        sample_records.append({
            "user_id": int(test_ids[idx]),
            "cluster_id": int(test_labels[idx]),
            "centroid_distance": _r(float(euclid_dists[idx])),
            "silhouette": _r(sil_val),
            "needs_review": bool(sil_val < 0.0),
        })

    review_users = [rec for rec in sample_records if rec["needs_review"]]
    worst_rec = min(sample_records, key=lambda rec: (rec["silhouette"], rec["user_id"]))

    report = {
        "status": "SUCCESS",
        "genre": genre,
        "split_counts": split_counts,
        "kmeans_params": KMEANS_PARAMS,
        "candidate_results": candidates,
        "selected_k": selected_k,
        "valid_silhouette": chosen_cand["valid_silhouette"],
        "full_test_metrics": {
            "test_silhouette": _r(test_sil_mean),
            "mean_squared_centroid_distance": _r(mean_sq_centroid_dist),
            "clusters": cluster_profiles,
        },
        "boundary_inspection": {
            "sampled_count": len(sample_records),
            "needs_review_count": len(review_users),
            "needs_review_user_ids": [r["user_id"] for r in review_users],
            "worst_user": {
                "user_id": worst_rec["user_id"],
                "cluster_id": worst_rec["cluster_id"],
                "silhouette": worst_rec["silhouette"],
                "centroid_distance": worst_rec["centroid_distance"],
            },
            "details": sample_records,
        },
        "manifest_path": str(ds.manifest_path),
    }

    if artifact_dir is not None:
        kdir = artifact_dir / "kmeans"
        kdir.mkdir(parents=True, exist_ok=True)
        report_path = kdir / f"{genre}.json"
        model_path = kdir / f"{genre}_model.pkl"
        assign_path = kdir / f"{genre}_assignments.json"

        with model_path.open("wb") as fh:
            pickle.dump(chosen_model, fh)

        assignments = {
            "genre": genre,
            "selected_k": selected_k,
            "test_assignments": [
                {
                    "user_id": int(test_ids[i]),
                    "cluster_id": int(test_labels[i]),
                    "centroid_distance": _r(float(euclid_dists[i])),
                    "silhouette": _r(float(test_sil_samples[i])),
                }
                for i in range(n_test)
            ],
        }
        write_json(assign_path, assignments)
        report["artifact_path"] = str(report_path)
        report["model_path"] = str(model_path)
        report["assignments_path"] = str(assign_path)
        write_json(report_path, report)

    return report


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    json_schema_parameters: dict[str, Any]
    ts_args_type: str
    ts_output_type: str
    handler: Callable[[dict[str, Any]], dict[str, Any]]


def _pca_spec(artifact_dir: Path, dataset: SharedDataset) -> ToolSpec:
    genre_prop = {
        "type": "string",
        "enum": list(GENRES_SORTED),
        "description": "单个 MovieLens 英文电影类型名（每次调用仅处理一种电影类型）",
    }
    return ToolSpec(
        name="evaluate_genre_pca",
        description=(
            "对单个电影类型偏好用户执行完整的 PCA 降维评估流程："
            "复用全局划分清单筛选该类高分次数>=5的用户，评估候选维数 2/4/6/8/10/12，"
            "自动选维（累计解释方差比与验证近邻保留率均>=80%的最小维数，否则18维），"
            "完成全测试集验收与最多32人等距抽查，保存完整明细并返回该类完整评估报告。"
        ),
        json_schema_parameters={
            "type": "object",
            "properties": {"genre": genre_prop},
            "required": ["genre"],
        },
        ts_args_type="{ genre: string }",
        ts_output_type=(
            "{\n"
            "    status: 'SUCCESS' | 'FAILED';\n"
            "    genre: string;\n"
            "    reason?: string;\n"
            "    split_counts?: { fit: number; valid: number; test: number };\n"
            "    candidate_results?: Array<{\n"
            "      dim: number; valid: boolean; reason?: string;\n"
            "      cumulative_explained_variance_ratio?: number;\n"
            "      valid_retention?: number; valid_rmse?: number; meets_threshold?: boolean;\n"
            "    }>;\n"
            "    recommended_dim?: number;\n"
            "    compression_ratio?: number;\n"
            "    selected_explained_variance_ratio?: number;\n"
            "    full_test_metrics?: { test_retention: number; test_rmse: number; acceptance_status: '通过' | '需复核' };\n"
            "    sample_inspection?: {\n"
            "      sampled_count: number; sample_mean_retention: number;\n"
            "      fallback_candidate_count: number; fallback_candidate_user_ids: number[];\n"
            "      worst_user: { user_id: number; retained_count: number };\n"
            "      details: Array<{ user_id: number; retained_count: number; retention_rate: number; fallback_candidate: boolean; original_top10: number[]; reduced_top10: number[] }>;\n"
            "    };\n"
            "    artifact_path?: string;\n"
            "  }"
        ),
        handler=lambda args: evaluate_genre_pca(
            str(args.get("genre", "")),
            artifact_dir=artifact_dir,
            dataset=dataset,
        ),
    )


def _kmeans_spec(artifact_dir: Path, dataset: SharedDataset) -> ToolSpec:
    genre_prop = {
        "type": "string",
        "enum": list(GENRES_SORTED),
        "description": "单个 MovieLens 英文电影类型名（每次调用仅处理一种电影类型）",
    }
    return ToolSpec(
        name="evaluate_genre_kmeans",
        description=(
            "对单个电影类型偏好用户执行完整的 K-means 聚类与边界核查流程："
            "复用全局划分清单筛选该类高分次数>=5的用户，在拟合集训练 K=2..6 候选模型，"
            "以验证集平均轮廓系数选 K，输出测试集平均轮廓系数、平均平方簇心距离、各簇占比与 Top-3 偏好，"
            "并等距抽查最多32名测试用户标记负轮廓系数边界用户，保存报告/模型/归属与明细并返回完整报告。"
        ),
        json_schema_parameters={
            "type": "object",
            "properties": {"genre": genre_prop},
            "required": ["genre"],
        },
        ts_args_type="{ genre: string }",
        ts_output_type=(
            "{\n"
            "    status: 'SUCCESS' | 'FAILED';\n"
            "    genre: string;\n"
            "    reason?: string;\n"
            "    split_counts?: { fit: number; valid: number; test: number };\n"
            "    candidate_results?: Array<{ k: number; valid: boolean; reason?: string; valid_silhouette?: number; valid_active_clusters?: number }>;\n"
            "    selected_k?: number;\n"
            "    valid_silhouette?: number;\n"
            "    full_test_metrics?: {\n"
            "      test_silhouette: number; mean_squared_centroid_distance: number;\n"
            "      clusters: Array<{ cluster_id: number; fit_count: number; test_count: number; test_ratio: number; top3_preferences: Array<{ genre: string; weight: number }> }>;\n"
            "    };\n"
            "    boundary_inspection?: {\n"
            "      sampled_count: number; needs_review_count: number; needs_review_user_ids: number[];\n"
            "      worst_user: { user_id: number; cluster_id: number; silhouette: number; centroid_distance: number };\n"
            "      details: Array<{ user_id: number; cluster_id: number; centroid_distance: number; silhouette: number; needs_review: boolean }>;\n"
            "    };\n"
            "    artifact_path?: string;\n"
            "  }"
        ),
        handler=lambda args: evaluate_genre_kmeans(
            str(args.get("genre", "")),
            artifact_dir=artifact_dir,
            dataset=dataset,
        ),
    )


def _platform_extra_specs() -> dict[str, ToolSpec]:
    """Expose existing platform analytics & knowledge-graph tools for general chat PTC sessions."""
    def _wrap_recommend(alg: str):
        def _run(args: dict[str, Any]) -> dict[str, Any]:
            gt = graph_tools.tools_ready()
            uid = int(args["user_id"])
            count = int(args.get("count", 10))
            exclude = args.get("exclude_genres") or []
            if alg == "content":
                return gt.recommend_content(uid, count=count, exclude_genres=exclude)
            return gt.recommend_item_item(
                uid, count=count, exclude_genres=exclude, neighbors=int(args.get("neighbors", 20))
            )
        return _run

    def _wrap_link(alg: str):
        def _run(args: dict[str, Any]) -> dict[str, Any]:
            gt = graph_tools.tools_ready()
            kwargs = {
                "movie_id": int(args["movie_id"]) if args.get("movie_id") else None,
                "user_id": int(args["user_id"]) if args.get("user_id") else None,
                "genre": str(args["genre"]) if args.get("genre") else None,
                "count": int(args.get("count", 10)),
            }
            if alg == "pagerank":
                if args.get("damping") is not None:
                    kwargs["damping"] = float(args["damping"])
                return gt.link_pagerank(**kwargs)
            if args.get("steps") is not None:
                kwargs["steps"] = int(args["steps"])
            return gt.link_random_walk(**kwargs)
        return _run

    return {
        "cleaning_report_tool": ToolSpec(
            name="cleaning_report_tool",
            description="查看已登记的 Hadoop 数据清洗与五维质量评估报告及异常处置统计",
            json_schema_parameters={
                "type": "object",
                "properties": {"table": {"type": "string", "enum": ["all", "ratings", "users", "movies"]}},
                "required": [],
            },
            ts_args_type="{ table?: 'all' | 'ratings' | 'users' | 'movies' }",
            ts_output_type="Record<string, JsonValue>",
            handler=lambda args: cleaning.inspect_cleaning(str(args.get("table", "all"))),
        ),
        "predict_rating_tool": ToolSpec(
            name="predict_rating_tool",
            description="预测指定用户对指定电影给出高分（>=4分）的概率，支持逻辑回归或决策树",
            json_schema_parameters={
                "type": "object",
                "properties": {
                    "user_id": {"type": "integer"},
                    "movie_id": {"type": "integer"},
                    "algorithm": {"type": "string", "enum": ["logistic_regression", "decision_tree"]},
                },
                "required": ["user_id", "movie_id"],
            },
            ts_args_type="{ user_id: number; movie_id: number; algorithm?: 'logistic_regression' | 'decision_tree' }",
            ts_output_type="Record<string, JsonValue>",
            handler=lambda args: analytics.predict(
                int(args["user_id"]),
                int(args["movie_id"]),
                str(args.get("algorithm", "logistic_regression")),
            ),
        ),
        "content_recommend_tool": ToolSpec(
            name="content_recommend_tool",
            description="基于知识图谱历史高分与电影类型关系，为指定用户生成基于内容的电影推荐",
            json_schema_parameters={
                "type": "object",
                "properties": {
                    "user_id": {"type": "integer"},
                    "count": {"type": "integer"},
                    "exclude_genres": {"type": "array", "items": {"type": "string", "enum": list(GENRES_SORTED)}},
                },
                "required": ["user_id"],
            },
            ts_args_type="{ user_id: number; count?: number; exclude_genres?: string[] }",
            ts_output_type="Record<string, JsonValue>",
            handler=_wrap_recommend("content"),
        ),
        "item_item_recommend_tool": ToolSpec(
            name="item_item_recommend_tool",
            description="基于知识图谱共同高分关系，为指定用户生成 Item-Item 协同过滤电影推荐",
            json_schema_parameters={
                "type": "object",
                "properties": {
                    "user_id": {"type": "integer"},
                    "count": {"type": "integer"},
                    "exclude_genres": {"type": "array", "items": {"type": "string", "enum": list(GENRES_SORTED)}},
                    "neighbors": {"type": "integer"},
                },
                "required": ["user_id"],
            },
            ts_args_type="{ user_id: number; count?: number; exclude_genres?: string[]; neighbors?: number }",
            ts_output_type="Record<string, JsonValue>",
            handler=_wrap_recommend("item_item"),
        ),
        "pagerank_link_tool": ToolSpec(
            name="pagerank_link_tool",
            description="在电影知识图谱投影上运行 PageRank 分析电影节点重要性或关联排序",
            json_schema_parameters={
                "type": "object",
                "properties": {
                    "movie_id": {"type": "integer"},
                    "user_id": {"type": "integer"},
                    "genre": {"type": "string", "enum": list(GENRES_SORTED)},
                    "count": {"type": "integer"},
                    "damping": {"type": "number"},
                },
                "required": [],
            },
            ts_args_type="{ movie_id?: number; user_id?: number; genre?: string; count?: number; damping?: number }",
            ts_output_type="Record<string, JsonValue>",
            handler=_wrap_link("pagerank"),
        ),
        "random_walk_link_tool": ToolSpec(
            name="random_walk_link_tool",
            description="在电影知识图谱投影上运行有限步随机游走分析电影节点关联排序",
            json_schema_parameters={
                "type": "object",
                "properties": {
                    "movie_id": {"type": "integer"},
                    "user_id": {"type": "integer"},
                    "genre": {"type": "string", "enum": list(GENRES_SORTED)},
                    "count": {"type": "integer"},
                    "steps": {"type": "integer"},
                },
                "required": [],
            },
            ts_args_type="{ movie_id?: number; user_id?: number; genre?: string; count?: number; steps?: number }",
            ts_output_type="Record<string, JsonValue>",
            handler=_wrap_link("random_walk"),
        ),
    }


def build_tool_registry(
    scope: str,
    *,
    artifact_dir: Path,
    dataset: SharedDataset,
) -> dict[str, ToolSpec]:
    """Build tool registry for a domain scope ('pca', 'kmeans', 'genre_all', or 'platform')."""
    if scope == "pca":
        return {"evaluate_genre_pca": _pca_spec(artifact_dir, dataset)}
    if scope == "kmeans":
        return {"evaluate_genre_kmeans": _kmeans_spec(artifact_dir, dataset)}
    if scope == "genre_all":
        return {
            "evaluate_genre_pca": _pca_spec(artifact_dir, dataset),
            "evaluate_genre_kmeans": _kmeans_spec(artifact_dir, dataset),
        }
    if scope == "platform":
        reg: dict[str, ToolSpec] = {
            "evaluate_genre_pca": _pca_spec(artifact_dir, dataset),
            "evaluate_genre_kmeans": _kmeans_spec(artifact_dir, dataset),
        }
        reg.update(_platform_extra_specs())
        return reg
    raise ValueError(f"不支持的工具域：{scope}")


def standard_openai_tools(registry: dict[str, ToolSpec]) -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": spec.name,
                "description": spec.description,
                "parameters": spec.json_schema_parameters,
            },
        }
        for spec in registry.values()
    ]


def ptc_openai_tools() -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": "run_code",
                "description": (
                    "在隔离的 TypeScript 运行环境中执行异步程序，通过 `await tools.<name>(args)` 编排工具调用、"
                    "循环、筛选与汇总，仅将 `return` 或 `inspect(...)` 的精炼摘要返回模型上下文。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "description": {
                            "type": "string",
                            "description": "用一句话说明本段 TypeScript 程序要完成的分析步骤",
                        },
                        "code": {
                            "type": "string",
                            "description": (
                                "要执行的 TypeScript 异步函数体（支持顶层 await 与 return，不要写 import/export）。"
                                "请通过 `await tools.<toolName>(args)` 调用工具，并在代码内筛选与汇总后返回必要摘要。"
                            ),
                        },
                    },
                    "required": ["description", "code"],
                },
            },
        }
    ]


def render_ptc_typescript_sdk(registry: dict[str, ToolSpec]) -> str:
    """Generate DSH-style TypeScript SDK declarations (`ToolArgsMap` / `ToolOutputMap` / `tools`) for PTC system prompt."""
    args_entries = "\n".join(f"  {spec.name}: {spec.ts_args_type};" for spec in registry.values())
    out_entries = "\n".join(f"  {spec.name}: {spec.ts_output_type};" for spec in registry.values())
    doc_lines = "\n".join(f"// - tools.{spec.name}: {spec.description}" for spec in registry.values())
    return (
        "```ts\n"
        "// Available programmatic tools (invoke via `await tools.<name>(args)`)\n"
        f"{doc_lines}\n\n"
        "type JsonValue = null | boolean | number | string | JsonValue[] | { [key: string]: JsonValue };\n\n"
        "interface ToolArgsMap {\n"
        f"{args_entries}\n"
        "}\n\n"
        "interface ToolOutputMap {\n"
        f"{out_entries}\n"
        "}\n\n"
        "declare class ToolCallError extends Error {\n"
        "  readonly toolName: string;\n"
        "  readonly code: string;\n"
        "}\n\n"
        "declare const tools: {\n"
        "  [K in keyof ToolOutputMap]: (args: ToolArgsMap[K]) => Promise<ToolOutputMap[K]>;\n"
        "};\n\n"
        "declare function inspect(...values: unknown[]): void;\n"
        "```"
    )


def summarize_tool_report_for_check(tool_name: str, report: dict[str, Any]) -> dict[str, Any]:
    """Extract canonical fields for Standard vs. PTC consistency verification."""
    if report.get("status") != "SUCCESS":
        return {
            "tool": tool_name,
            "status": report.get("status"),
            "genre": report.get("genre"),
            "reason": report.get("reason"),
        }
    if tool_name == "evaluate_genre_pca":
        ft = report["full_test_metrics"]
        si = report["sample_inspection"]
        return {
            "tool": tool_name,
            "status": "SUCCESS",
            "genre": report["genre"],
            "split_counts": report["split_counts"],
            "recommended_dim": report["recommended_dim"],
            "compression_ratio": report["compression_ratio"],
            "test_retention": ft["test_retention"],
            "test_rmse": ft["test_rmse"],
            "acceptance_status": ft["acceptance_status"],
            "fallback_candidate_count": si["fallback_candidate_count"],
            "sampled_count": si["sampled_count"],
            "worst_user": si["worst_user"],
        }
    if tool_name == "evaluate_genre_kmeans":
        ft = report["full_test_metrics"]
        bi = report["boundary_inspection"]
        return {
            "tool": tool_name,
            "status": "SUCCESS",
            "genre": report["genre"],
            "split_counts": report["split_counts"],
            "selected_k": report["selected_k"],
            "valid_silhouette": report["valid_silhouette"],
            "test_silhouette": ft["test_silhouette"],
            "mean_squared_centroid_distance": ft["mean_squared_centroid_distance"],
            "needs_review_count": bi["needs_review_count"],
            "sampled_count": bi["sampled_count"],
            "worst_user": bi["worst_user"],
        }
    return {"tool": tool_name, "status": report.get("status")}


def expected_batch_genres() -> list[str]:
    return list(BATCH_GENRES)
