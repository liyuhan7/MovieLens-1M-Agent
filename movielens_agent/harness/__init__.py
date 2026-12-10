"""Dual-mode tool-calling harness (Standard vs. Programmatic Tool Calling) for MovieLens analytics."""
from __future__ import annotations

from pathlib import Path

from movielens_agent.config import workspace_dir

BATCH_GENRES: tuple[str, ...] = (
    "Action",
    "Adventure",
    "Animation",
    "Comedy",
    "Crime",
    "Drama",
    "Horror",
    "Romance",
    "Sci-Fi",
    "Thriller",
)


def harness_dir() -> Path:
    return workspace_dir() / "harness"


def shared_dir() -> Path:
    return harness_dir() / "shared"


def harness_runs_dir() -> Path:
    return harness_dir() / "runs"


def comparisons_dir() -> Path:
    return harness_dir() / "comparisons"
