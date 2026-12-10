"""Shared T1 18-genre user preference profiles, global split manifest, and equidistant sampling."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from movielens_agent.cleaning import load_verified_tables
from movielens_agent.config import GENRES, T1, cleaning_dir
from movielens_agent.harness import shared_dir
from movielens_agent.provenance import read_json, write_json

GENRES_SORTED: tuple[str, ...] = tuple(sorted(GENRES))
assert GENRES_SORTED == GENRES, "GENRES in config must be sorted lexicographically"

SPLIT_SEED = 42
MIN_TOTAL_RATINGS = 20
HIGH_RATING_THRESHOLD = 4
MIN_GENRE_HIGH_COUNT = 5


@dataclass(frozen=True)
class SharedDataset:
    user_ids: np.ndarray          # (N,) int32, ascending
    profiles: np.ndarray          # (N, 18) float64, high-rating genre share (sum=1 per user)
    high_counts: np.ndarray       # (N, 18) int32, per-genre high-rating counts
    fit_indices: np.ndarray       # indices into user_ids (sorted by user_id asc)
    valid_indices: np.ndarray     # indices into user_ids (sorted by user_id asc)
    test_indices: np.ndarray      # indices into user_ids (sorted by user_id asc)
    manifest: dict[str, Any]
    manifest_path: Path


def equidistant_sample_indices(n: int, max_samples: int = 32) -> list[int]:
    """Select m = min(max_samples, n) equidistant indices: floor(i*(n-1)/(m-1))."""
    if n <= 0:
        return []
    m = min(max_samples, n)
    if m == 1:
        return [0]
    return [(i * (n - 1)) // (m - 1) for i in range(m)]


def _build_movie_genre_matrix(movies: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    movie_ids = movies["movie_id"].to_numpy(dtype=np.int32)
    genre_to_idx = {g: idx for idx, g in enumerate(GENRES_SORTED)}
    matrix = np.zeros((len(movie_ids), len(GENRES_SORTED)), dtype=np.int8)
    for row_idx, raw in enumerate(movies["genres"].astype(str)):
        for token in raw.split("|"):
            j = genre_to_idx.get(token)
            if j is not None:
                matrix[row_idx, j] = 1
    return movie_ids, matrix


def build_or_load_shared_dataset(*, force_rebuild: bool = False) -> SharedDataset:
    """Build (or load cached) T1 18-genre user profiles and global 64/16/20 split manifest."""
    base = shared_dir()
    base.mkdir(parents=True, exist_ok=True)
    manifest_path = base / "global_split.json"
    cache_path = base / "profiles.npz"

    report_path = cleaning_dir() / "report.json"
    fast_ratings_sha = ""
    if report_path.is_file():
        try:
            fast_ratings_sha = (read_json(report_path).get("cleaned_sha256") or {}).get("ratings", "")
        except (OSError, ValueError):
            fast_ratings_sha = ""

    if not force_rebuild and manifest_path.is_file() and cache_path.is_file():
        manifest = read_json(manifest_path)
        if (
            fast_ratings_sha
            and manifest.get("ratings_sha256") == fast_ratings_sha
            and manifest.get("t1") == T1
            and manifest.get("seed") == SPLIT_SEED
            and manifest.get("feature_names") == list(GENRES_SORTED)
        ):
            data = np.load(cache_path)
            return SharedDataset(
                user_ids=data["user_ids"],
                profiles=data["profiles"],
                high_counts=data["high_counts"],
                fit_indices=data["fit_indices"],
                valid_indices=data["valid_indices"],
                test_indices=data["test_indices"],
                manifest=manifest,
                manifest_path=manifest_path,
            )

    cleaning_report, tables = load_verified_tables()
    ratings_sha = (cleaning_report.get("cleaned_sha256") or {}).get("ratings", "")

    ratings = tables["ratings"]
    movies = tables["movies"]

    t1_ratings = ratings[ratings["timestamp"] <= T1]
    rating_counts = t1_ratings.groupby("user_id").size()
    high_ratings = t1_ratings[t1_ratings["rating"] >= HIGH_RATING_THRESHOLD]
    high_rating_users = set(high_ratings["user_id"].unique().tolist())

    eligible_ids = sorted(
        int(uid)
        for uid, cnt in rating_counts.items()
        if int(cnt) >= MIN_TOTAL_RATINGS and int(uid) in high_rating_users
    )
    user_ids = np.array(eligible_ids, dtype=np.int32)
    n_users = len(user_ids)
    if n_users == 0:
        raise RuntimeError("截至 T1 无满足筛选条件的用户")

    movie_ids, movie_genre_mat = _build_movie_genre_matrix(movies)
    user_indexer = pd.Index(user_ids).get_indexer(high_ratings["user_id"])
    keep = user_indexer >= 0
    u_pos = user_indexer[keep]
    m_pos = pd.Index(movie_ids).get_indexer(high_ratings["movie_id"].to_numpy()[keep])
    if np.any(m_pos < 0):
        raise RuntimeError("高分评分中存在未知电影 ID")

    high_counts = np.zeros((n_users, len(GENRES_SORTED)), dtype=np.int32)
    np.add.at(high_counts, u_pos, movie_genre_mat[m_pos])

    row_totals = high_counts.sum(axis=1, keepdims=True).astype(np.float64)
    if np.any(row_totals <= 0):
        raise RuntimeError("存在高分类型总计数为 0 的异常用户")
    profiles = high_counts.astype(np.float64) / row_totals

    rng = np.random.default_rng(SPLIT_SEED)
    perm = rng.permutation(n_users)
    cut1 = int(0.64 * n_users)
    cut2 = int(0.80 * n_users)

    fit_indices = np.sort(perm[:cut1]).astype(np.int32)
    valid_indices = np.sort(perm[cut1:cut2]).astype(np.int32)
    test_indices = np.sort(perm[cut2:]).astype(np.int32)

    manifest: dict[str, Any] = {
        "ratings_sha256": ratings_sha,
        "t1": T1,
        "seed": SPLIT_SEED,
        "min_total_ratings": MIN_TOTAL_RATINGS,
        "high_rating_threshold": HIGH_RATING_THRESHOLD,
        "min_genre_high_count": MIN_GENRE_HIGH_COUNT,
        "feature_names": list(GENRES_SORTED),
        "profile_normalization": "per_user_high_genre_count_share_sum_to_1",
        "total_eligible_users": n_users,
        "split_counts": {
            "fit": int(len(fit_indices)),
            "valid": int(len(valid_indices)),
            "test": int(len(test_indices)),
        },
        "fit_user_ids": user_ids[fit_indices].tolist(),
        "valid_user_ids": user_ids[valid_indices].tolist(),
        "test_user_ids": user_ids[test_indices].tolist(),
    }
    write_json(manifest_path, manifest)
    np.savez_compressed(
        cache_path,
        user_ids=user_ids,
        profiles=profiles,
        high_counts=high_counts,
        fit_indices=fit_indices,
        valid_indices=valid_indices,
        test_indices=test_indices,
    )
    return SharedDataset(
        user_ids=user_ids,
        profiles=profiles,
        high_counts=high_counts,
        fit_indices=fit_indices,
        valid_indices=valid_indices,
        test_indices=test_indices,
        manifest=manifest,
        manifest_path=manifest_path,
    )


def select_genre_splits(
    dataset: SharedDataset,
    genre: str,
    *,
    min_high_count: int = MIN_GENRE_HIGH_COUNT,
) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """Filter fit/valid/test subsets to users with >= min_high_count high ratings in `genre`."""
    if genre not in GENRES_SORTED:
        raise ValueError(f"未知电影类型：{genre}")
    g_idx = GENRES_SORTED.index(genre)
    result: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    for split_name, indices in (
        ("fit", dataset.fit_indices),
        ("valid", dataset.valid_indices),
        ("test", dataset.test_indices),
    ):
        mask = dataset.high_counts[indices, g_idx] >= min_high_count
        chosen = indices[mask]
        result[split_name] = (dataset.user_ids[chosen], dataset.profiles[chosen])
    return result
