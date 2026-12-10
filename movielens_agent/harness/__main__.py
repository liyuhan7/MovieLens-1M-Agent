"""CLI entry point for running Standard vs. PTC dual-mode comparisons."""
from __future__ import annotations

import argparse
import json
import sys

from movielens_agent.harness.engine import PRESET_SCENARIOS, run_comparison


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="MovieLens 工具调用模式对照 CLI")
    parser.add_argument(
        "--preset",
        choices=[p["id"] for p in PRESET_SCENARIOS] + ["all"],
        default="all",
        help="选择要运行的预设分析场景（默认 all 依次运行 4 组双模式对照）",
    )
    args = parser.parse_args(argv)

    targets = PRESET_SCENARIOS if args.preset == "all" else [p for p in PRESET_SCENARIOS if p["id"] == args.preset]
    summary = []
    for preset in targets:
        print(f"=== Running comparison: {preset['id']} ({preset['label']}) ===", flush=True)
        rec = run_comparison(
            preset["prompt"],
            scope=preset["scope"],  # type: ignore[arg-type]
            label=preset["label"],
            scenario_id=preset["id"],
            modes=("standard", "ptc"),
        )
        m = rec["metrics"]
        c = rec["consistency"]
        item = {
            "scenario_id": preset["id"],
            "label": preset["label"],
            "comparison_id": rec["comparison_id"],
            "model": rec["model"],
            "consistent": c["consistent"],
            "mismatches": c["mismatches"],
            "standard_tokens": m["total_tokens"]["standard"],
            "ptc_tokens": m["total_tokens"]["ptc"],
            "saving_pct": m["total_tokens"]["saving_pct"],
            "prompt_tokens": m["prompt_tokens"],
            "completion_tokens": m["completion_tokens"],
            "llm_requests": m["llm_requests"],
            "actual_tool_calls": m["actual_tool_calls"],
            "returned_chars": m["returned_chars_to_model"],
            "elapsed_seconds": m["elapsed_seconds"],
        }
        summary.append(item)
        print(json.dumps(item, ensure_ascii=False, indent=2), flush=True)

    print("\n=== ALL COMPARISONS COMPLETED ===", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
