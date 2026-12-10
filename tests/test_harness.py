"""Unit tests for dual-mode Standard vs. PTC harness, single-genre PCA/K-Means tools, and API routes."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

import numpy as np
from fastapi.testclient import TestClient

from movielens_agent import cleaning as cleaning_mod
from movielens_agent.harness import dataset as dataset_mod
from movielens_agent.harness.dataset import (
    build_or_load_shared_dataset,
    equidistant_sample_indices,
    select_genre_splits,
)
from movielens_agent.harness.engine import run_comparison
from movielens_agent.harness.ptc_runtime import execute_typescript_ptc
from movielens_agent.harness.tools import (
    build_tool_registry,
    evaluate_genre_kmeans,
    evaluate_genre_pca,
    render_ptc_typescript_sdk,
)
from movielens_agent.server import app


class HarnessTests(unittest.TestCase):
    def test_equidistant_sampling_rules(self):
        self.assertEqual(equidistant_sample_indices(0, 32), [])
        self.assertEqual(equidistant_sample_indices(1, 32), [0])
        self.assertEqual(equidistant_sample_indices(5, 32), [0, 1, 2, 3, 4])
        idx = equidistant_sample_indices(100, 32)
        self.assertEqual(len(idx), 32)
        self.assertEqual(idx[0], 0)
        self.assertEqual(idx[-1], 99)
        self.assertEqual(idx, sorted(set(idx)))

    def test_shared_dataset_and_single_genre_tools(self):
        ds = build_or_load_shared_dataset()
        self.assertEqual(ds.profiles.shape[1], 18)
        self.assertTrue(np.allclose(ds.profiles.sum(axis=1), 1.0, atol=1e-9))
        self.assertTrue(np.all(np.diff(ds.user_ids) > 0))
        self.assertEqual(
            len(ds.fit_indices) + len(ds.valid_indices) + len(ds.test_indices),
            len(ds.user_ids),
        )
        self.assertEqual(len(ds.fit_indices), int(0.64 * len(ds.user_ids)))
        self.assertEqual(len(ds.fit_indices) + len(ds.valid_indices), int(0.80 * len(ds.user_ids)))

        splits = select_genre_splits(ds, "Action")
        for name in ("fit", "valid", "test"):
            uids, mat = splits[name]
            self.assertGreater(len(uids), 0)
            self.assertEqual(mat.shape, (len(uids), 18))
            self.assertTrue(np.all(np.diff(uids) > 0))

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            pca_res = evaluate_genre_pca("Action", artifact_dir=tmp_path, dataset=ds)
            self.assertEqual(pca_res["status"], "SUCCESS")
            self.assertEqual(len(pca_res["candidate_results"]), 6)
            self.assertIn(pca_res["recommended_dim"], (2, 4, 6, 8, 10, 12, 18))
            self.assertEqual(
                pca_res["sample_inspection"]["sampled_count"],
                min(32, pca_res["split_counts"]["test"]),
            )
            self.assertTrue(Path(pca_res["artifact_path"]).is_file())

            km_res = evaluate_genre_kmeans("Action", artifact_dir=tmp_path, dataset=ds)
            self.assertEqual(km_res["status"], "SUCCESS")
            self.assertEqual(len(km_res["candidate_results"]), 5)
            self.assertIn(km_res["selected_k"], (2, 3, 4, 5, 6))
            self.assertEqual(
                km_res["boundary_inspection"]["sampled_count"],
                min(32, km_res["split_counts"]["test"]),
            )
            self.assertTrue(Path(km_res["artifact_path"]).is_file())
            self.assertTrue(Path(km_res["model_path"]).is_file())
            self.assertTrue(Path(km_res["assignments_path"]).is_file())

    def test_node24_typescript_ptc_runtime_and_sandbox(self):
        ds = build_or_load_shared_dataset()
        with tempfile.TemporaryDirectory() as tmp:
            registry = build_tool_registry("pca", artifact_dir=Path(tmp), dataset=ds)
            sdk = render_ptc_typescript_sdk(registry)
            self.assertIn("interface ToolArgsMap", sdk)
            self.assertIn("evaluate_genre_pca", sdk)

            code = """
            interface SummaryRow { genre: string; dim: number; retention: number; }
            const targets: string[] = ["Action", "Crime"];
            const rows: SummaryRow[] = [];
            for (const genre of targets) {
              const r = await tools.evaluate_genre_pca({ genre });
              rows.push({
                genre: r.genre,
                dim: r.recommended_dim ?? 18,
                retention: r.full_test_metrics?.test_retention ?? 0,
              });
            }
            inspect({ totalProcessed: rows.length });
            return rows;
            """
            exec_res = execute_typescript_ptc(
                code=code,
                description="批量评估两个类型的 PCA 降维并提取摘要",
                registry=registry,
            )
            self.assertTrue(exec_res.ok, exec_res.error)
            self.assertEqual(len(exec_res.sub_calls), 2)
            self.assertEqual([c.arguments["genre"] for c in exec_res.sub_calls], ["Action", "Crime"])
            self.assertIsInstance(exec_res.return_value, list)
            self.assertEqual(len(exec_res.return_value), 2)
            self.assertLess(
                len(exec_res.output_for_model),
                sum(c.raw_result_chars for c in exec_res.sub_calls),
            )

            escape_res = execute_typescript_ptc(
                code="const p = (process as any).env; return p;",
                description="验证沙箱隔离",
                registry=registry,
            )
            self.assertFalse(escape_res.ok)

    def test_dual_mode_comparison_mock_llm_and_routes(self):
        real_cleaning_dir = Path(__file__).resolve().parents[1] / "outputs" / "workspace" / "cleaning"
        orig_load = cleaning_mod.load_verified_tables

        def fake_llm(messages: list[dict[str, Any]], *, tools: list[dict[str, Any]] | None = None, **kwargs):
            tool_names = [t["function"]["name"] for t in (tools or [])]
            is_ptc = tool_names == ["run_code"]
            has_tool_reply = any(m.get("role") == "tool" for m in messages)
            prompt_chars = sum(len(json.dumps(m, ensure_ascii=False)) for m in messages)
            prompt_tokens = max(200, prompt_chars // 3)

            if not has_tool_reply:
                if is_ptc:
                    code = (
                        'const out = [];\n'
                        'for (const g of ["Action", "Drama"]) {\n'
                        '  const r = await tools.evaluate_genre_pca({ genre: g });\n'
                        '  out.push({ genre: r.genre, dim: r.recommended_dim, retention: r.full_test_metrics?.test_retention });\n'
                        '}\n'
                        'return out;'
                    )
                    return {
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "call_ptc_1",
                                    "type": "function",
                                    "function": {
                                        "name": "run_code",
                                        "arguments": json.dumps({"description": "评估 Action 和 Drama", "code": code}),
                                    },
                                }
                            ],
                        },
                        "request_id": "req_ptc_1",
                        "model": "mock-deepseek",
                        "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": 120, "total_tokens": prompt_tokens + 120, "cache_hit_tokens": 0, "cache_miss_tokens": prompt_tokens},
                        "latency_seconds": 0.05,
                    }
                return {
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {"id": "call_std_1", "type": "function", "function": {"name": "evaluate_genre_pca", "arguments": '{"genre":"Action"}'}},
                            {"id": "call_std_2", "type": "function", "function": {"name": "evaluate_genre_pca", "arguments": '{"genre":"Drama"}'}},
                        ],
                    },
                    "request_id": "req_std_1",
                    "model": "mock-deepseek",
                    "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": 60, "total_tokens": prompt_tokens + 60, "cache_hit_tokens": 0, "cache_miss_tokens": prompt_tokens},
                    "latency_seconds": 0.05,
                }

            return {
                "message": {"role": "assistant", "content": "| 类型 | 结论 |\n|---|---|\n| Action | 完成 |\n| Drama | 完成 |"},
                "request_id": "req_final",
                "model": "mock-deepseek",
                "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": 80, "total_tokens": prompt_tokens + 80, "cache_hit_tokens": 0, "cache_miss_tokens": prompt_tokens},
                "latency_seconds": 0.04,
            }

        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"ML_WORKSPACE_DIR": tmp}), patch.object(
                dataset_mod, "load_verified_tables", lambda source_dir=None: orig_load(real_cleaning_dir)
            ):
                comp = run_comparison(
                    "评估 Action 和 Drama 的 PCA 降维",
                    scope="pca",
                    label="测试对照",
                    llm_caller=fake_llm,
                )
                self.assertTrue(comp["consistency"]["consistent"])
                self.assertEqual(comp["metrics"]["actual_tool_calls"], {"standard": 2, "ptc": 2})
                self.assertLess(
                    comp["metrics"]["total_tokens"]["ptc"],
                    comp["metrics"]["total_tokens"]["standard"],
                )

                client = TestClient(app)
                self.assertEqual(client.get("/compare").status_code, 200)
                presets_resp = client.get("/api/harness/presets")
                self.assertEqual(presets_resp.status_code, 200)
                self.assertEqual(len(presets_resp.json()["presets"]), 4)
                list_resp = client.get("/api/harness/comparisons")
                self.assertEqual(list_resp.status_code, 200)
                self.assertTrue(
                    any(c["comparison_id"] == comp["comparison_id"] for c in list_resp.json()["comparisons"])
                )


if __name__ == "__main__":
    unittest.main()
