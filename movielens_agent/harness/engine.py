"""Dual-mode tool-calling engine (Standard vs. PTC), Token accounting, and comparison persistence."""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from movielens_agent import llm
from movielens_agent.harness import comparisons_dir, harness_runs_dir
from movielens_agent.harness.dataset import build_or_load_shared_dataset
from movielens_agent.harness.ptc_runtime import execute_typescript_ptc
from movielens_agent.harness.tools import (
    ToolSpec,
    build_tool_registry,
    ptc_openai_tools,
    render_ptc_typescript_sdk,
    standard_openai_tools,
    summarize_tool_report_for_check,
)
from movielens_agent.provenance import read_json, write_json

DEFAULT_TEMPERATURE = 0.0
DEFAULT_MAX_TOKENS = 4096
DEFAULT_TIMEOUT_SEC = 120
DEFAULT_MAX_TURNS = 24

PRESET_SCENARIOS: list[dict[str, str]] = [
    {
        "id": "pca_single",
        "label": "动作片画像降维验收",
        "scope": "pca",
        "prompt": (
            "请对动作片（Action）偏好用户的 18 维画像执行 PCA 降维验收分析："
            "1) 调用单类降维评估工具获取完整结果；"
            "2) 输出拟合/验证/测试三组人数、六个候选维数（2/4/6/8/10/12）的累计解释方差比、验证近邻保留率和重构 RMSE、"
            "自动选定的推荐维数、压缩比例 1-d/18、全测试集近邻保留率与重构 RMSE、验收状态（通过/需复核），"
            "以及等距抽查人数、抽查平均保留率、回退候选人数和最差抽查用户编号与保留数；"
            "3) 将全测试集指标与抽查统计分开说明，并简要分析该降维方案的压缩收益与近邻损失。"
        ),
    },
    {
        "id": "pca_batch",
        "label": "十类偏好用户批量降维验收",
        "scope": "pca",
        "prompt": (
            "请依次对 Action、Adventure、Animation、Comedy、Crime、Drama、Horror、Romance、Sci-Fi、Thriller "
            "这十类偏好用户的 18 维画像执行独立的 PCA 降维验收评估（每次处理一类，共十次，不得跳过任何类型）。"
            "完成后输出一张按上述类型顺序排列的统一汇总表，每类一行，包含：电影类型、拟合/验证/测试人数、推荐维数、"
            "压缩比例 1-d/18、测试近邻保留率、测试重构 RMSE、验收状态、回退候选人数、抽查人数、最差抽查用户编号及保留数；"
            "若存在异常类型请保留并注明原因；最后简要比较十类电影的压缩效果与近邻保留差异。"
        ),
    },
    {
        "id": "kmeans_single",
        "label": "动作片用户偏好分群核查",
        "scope": "kmeans",
        "prompt": (
            "请对动作片（Action）偏好用户的 18 维画像执行 K-means 聚类与边界用户核查："
            "1) 调用单类聚类评估工具获取完整结果；"
            "2) 输出拟合/验证/测试三组人数、候选簇数 K=2..6 的验证集平均轮廓系数、选定簇数 K、"
            "全测试集平均轮廓系数与平均平方簇心距离、各簇测试人数与占比、各簇拟合簇心权重最高的三个类型及实际权重；"
            "3) 报告等距抽查人数、需核查（个人轮廓系数为负）人数及编号、最差抽查用户编号与轮廓系数，"
            "并说明负轮廓系数仅提示边界风险而非分群错误。"
        ),
    },
    {
        "id": "kmeans_batch",
        "label": "十类偏好用户批量分群核查",
        "scope": "kmeans",
        "prompt": (
            "请依次对 Action、Adventure、Animation、Comedy、Crime、Drama、Horror、Romance、Sci-Fi、Thriller "
            "这十类偏好用户的 18 维画像执行独立的 K-means 聚类与边界核查（每次处理一类，共十次，不得跳过任何类型）。"
            "完成后输出一张按上述类型顺序排列的统一汇总表，每类一行，包含：电影类型、拟合/验证/测试人数、选定 K、"
            "验证平均轮廓系数、测试平均轮廓系数、测试平均平方簇心距离、需核查人数、抽查人数、最差抽查用户编号及轮廓系数；"
            "若存在异常类型请保留并注明原因；最后简要比较不同电影类型偏好人群的分群结构与边界风险差异。"
        ),
    },
]


def _extract_usage(raw_usage: dict[str, Any] | None) -> dict[str, int]:
    usage = raw_usage or {}
    prompt_tokens = int(usage.get("prompt_tokens") or 0)
    completion_tokens = int(usage.get("completion_tokens") or 0)
    total_tokens = int(usage.get("total_tokens") or (prompt_tokens + completion_tokens))
    cache_hit = int(
        usage.get("prompt_cache_hit_tokens")
        or (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
        or 0
    )
    cache_miss = int(
        usage.get("prompt_cache_miss_tokens")
        or max(prompt_tokens - cache_hit, 0)
    )
    return {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": total_tokens,
        "cache_hit_tokens": cache_hit,
        "cache_miss_tokens": cache_miss,
    }


def call_llm_with_usage(
    messages: list[dict[str, Any]],
    *,
    tools: list[dict[str, Any]] | None = None,
    temperature: float = DEFAULT_TEMPERATURE,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    timeout: int = DEFAULT_TIMEOUT_SEC,
) -> dict[str, Any]:
    """Call the configured OpenAI-compatible chat completion API and return message + token usage."""
    settings = llm._resolve_settings()
    if not settings["api_key"]:
        raise llm.ModelUnavailable("未配置大模型 API Key，请先在右上角「模型配置」中填写")

    model = settings["model"]
    endpoint = settings["endpoint"]
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "stream": False,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if "deepseek" in endpoint.lower() or "deepseek" in model.lower():
        payload["thinking"] = {"type": "disabled"}
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"

    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Authorization": "Bearer " + settings["api_key"],
            "Content-Type": "application/json",
        },
        method="POST",
    )
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.load(resp)
    except urllib.error.HTTPError as err:
        detail = ""
        try:
            detail = err.read().decode("utf-8", errors="ignore")[:300]
        except OSError:
            pass
        raise llm.ModelUnavailable(f"模型接口返回 HTTP {err.code}" + (f"：{detail}" if detail else "")) from None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as err:
        raise llm.ModelUnavailable(f"模型接口调用失败（{type(err).__name__}: {err}）") from None

    try:
        message = data["choices"][0]["message"]
    except (KeyError, IndexError, TypeError):
        raise llm.ModelUnavailable("模型接口未返回有效消息") from None

    return {
        "message": message,
        "request_id": str(data.get("id") or ""),
        "model": str(data.get("model") or model),
        "usage": _extract_usage(data.get("usage")),
        "latency_seconds": round(time.perf_counter() - started, 4),
    }


def _standard_system_prompt() -> str:
    return (
        "你是 MovieLens 大数据分析助手，当前运行在标准工具调用模式。\n"
        "请严格遵守：\n"
        "1. 必须调用提供的真实分析工具获取结果，严禁编造或估算任何统计指标、人数或用户编号。\n"
        "2. 当用户要求分析多个电影类型时，请对每个电影类型逐一独立调用对应的单类分析工具，不得遗漏或跳过；"
        "若某类返回失败或样本不足，请如实保留并说明原因。\n"
        "3. 所有分析完成后，使用清晰简洁的中文（Markdown 表格 + 要点分析）准确回答用户要求的全部指标，不输出原始长 JSON。"
    )


def _ptc_system_prompt(registry: dict[str, ToolSpec]) -> str:
    sdk = render_ptc_typescript_sdk(registry)
    return (
        "你是 MovieLens 大数据分析助手，当前运行在程序化工具调用（PTC / Code Mode）模式。\n"
        "你唯一的直接工具是 `run_code`。所有业务分析工具均以异步 TypeScript SDK 的形式暴露在 `run_code` 沙箱中。\n\n"
        "### 可用 TypeScript SDK 声明\n"
        f"{sdk}\n\n"
        "### PTC 编写与执行规范\n"
        "1. 使用 `run_code({ description, code })` 编写异步 TypeScript 函数体（支持顶层 `await` 与 `return`，不要写 `import`/`export`）。\n"
        "2. 通过 `await tools.<name>(args)` 调用业务工具；面对多类型任务时，请在一段 TS 程序中用循环依次调用每个类型，切勿拆成多次无意义的往返调用。\n"
        "3. 业务工具会自动将完整报告、模型与抽查明细落盘保存。请在 TS 代码中只提取回答用户所需的核心指标与汇总行，通过 `return` 或 `inspect()` 返回精炼摘要，避免把大体积明细（例如 32 名抽查用户的原始 Top-10 名单数组）原样回传到对话上下文。\n"
        "4. 若某类返回 `status !== 'SUCCESS'` 或抛出 `ToolCallError`，请在代码中捕获并保留 `genre` 与 `reason`，不得跳过或编造数据。\n"
        "5. 拿到 `run_code` 返回的结构化摘要后，用清晰简洁的中文（Markdown 表格 + 要点分析）准确呈现全部指标。"
    )


def run_agent_mode(
    prompt: str,
    *,
    mode: Literal["standard", "ptc"],
    scope: Literal["pca", "kmeans", "genre_all", "platform"] = "pca",
    temperature: float = DEFAULT_TEMPERATURE,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    max_turns: int = DEFAULT_MAX_TURNS,
    run_id: str | None = None,
    llm_caller=call_llm_with_usage,
) -> dict[str, Any]:
    """Run a single prompt under either Standard or PTC mode with full Token and trace accounting."""
    cleaned_prompt = (prompt or "").strip()
    if not cleaned_prompt:
        raise ValueError("请输入分析提示词")

    rid = run_id or f"{mode}_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}_{uuid.uuid4().hex[:8]}"
    run_dir = harness_runs_dir() / rid
    artifact_dir = run_dir / "artifacts"
    artifact_dir.mkdir(parents=True, exist_ok=True)

    dataset = build_or_load_shared_dataset()
    registry = build_tool_registry(scope, artifact_dir=artifact_dir, dataset=dataset)

    if mode == "standard":
        system_prompt = _standard_system_prompt()
        openai_tools = standard_openai_tools(registry)
    elif mode == "ptc":
        system_prompt = _ptc_system_prompt(registry)
        openai_tools = ptc_openai_tools()
    else:
        raise ValueError(f"不支持的执行模式：{mode}")

    system_chars = len(system_prompt)
    tool_schema_chars = len(json.dumps(openai_tools, ensure_ascii=False, separators=(",", ":")))

    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": cleaned_prompt},
    ]

    started = time.perf_counter()
    rounds: list[dict[str, Any]] = []
    tool_events: list[dict[str, Any]] = []
    ptc_blocks: list[dict[str, Any]] = []
    canonical_results: list[dict[str, Any]] = []

    totals = {
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "cache_hit_tokens": 0,
        "cache_miss_tokens": 0,
    }
    total_tool_return_chars_to_model = 0
    total_raw_tool_output_chars = 0
    actual_business_tool_calls = 0
    final_answer = ""
    actual_model = ""
    stop_reason = "completed"

    for turn in range(1, max_turns + 1):
        resp = llm_caller(
            messages,
            tools=openai_tools,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        msg = resp["message"]
        actual_model = resp["model"] or actual_model
        usage = resp["usage"]
        for key in totals:
            totals[key] += int(usage.get(key, 0))

        tool_calls = msg.get("tool_calls") or []
        assistant_entry: dict[str, Any] = {"role": "assistant", "content": msg.get("content") or ""}
        if tool_calls:
            assistant_entry["tool_calls"] = tool_calls
        messages.append(assistant_entry)

        rounds.append({
            "turn": turn,
            "request_id": resp["request_id"],
            "model": actual_model,
            "latency_seconds": resp["latency_seconds"],
            "usage": usage,
            "tool_call_count": len(tool_calls),
            "tool_names": [
                (tc.get("function") or {}).get("name", "") for tc in tool_calls
            ],
        })

        if not tool_calls:
            final_answer = (msg.get("content") or "").strip()
            break

        for tc in tool_calls:
            tc_id = str(tc.get("id") or f"call_{turn}_{uuid.uuid4().hex[:6]}")
            fn = tc.get("function") or {}
            fn_name = str(fn.get("name") or "")
            raw_args = fn.get("arguments") or "{}"
            try:
                parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                if not isinstance(parsed_args, dict):
                    parsed_args = {}
            except ValueError:
                parsed_args = {}

            if mode == "standard":
                spec = registry.get(fn_name)
                call_start = time.perf_counter()
                if spec is None:
                    result_obj: dict[str, Any] = {"status": "FAILED", "reason": f"未注册的工具：{fn_name}"}
                else:
                    try:
                        result_obj = spec.handler(parsed_args)
                    except Exception as exc:
                        result_obj = {"status": "FAILED", "reason": f"{type(exc).__name__}: {exc}"}

                elapsed_call = round(time.perf_counter() - call_start, 4)
                serialized = json.dumps(result_obj, ensure_ascii=False, separators=(",", ":"))
                actual_business_tool_calls += 1
                total_raw_tool_output_chars += len(serialized)
                total_tool_return_chars_to_model += len(serialized)

                summary = summarize_tool_report_for_check(fn_name, result_obj)
                canonical_results.append(summary)
                tool_events.append({
                    "turn": turn,
                    "call_id": tc_id,
                    "kind": "native",
                    "tool_name": fn_name,
                    "arguments": parsed_args,
                    "ok": result_obj.get("status", "SUCCESS") == "SUCCESS",
                    "elapsed_seconds": elapsed_call,
                    "raw_result_chars": len(serialized),
                    "returned_to_model_chars": len(serialized),
                    "artifact_path": result_obj.get("artifact_path"),
                    "summary": summary,
                })
                messages.append({
                    "role": "tool",
                    "tool_call_id": tc_id,
                    "content": serialized,
                })
            else:
                if fn_name != "run_code":
                    err_str = json.dumps(
                        {"ok": False, "error": f"PTC 模式下只能调用 run_code，不能直接调用 {fn_name}"},
                        ensure_ascii=False,
                    )
                    total_tool_return_chars_to_model += len(err_str)
                    messages.append({"role": "tool", "tool_call_id": tc_id, "content": err_str})
                    continue

                code_src = str(parsed_args.get("code") or "")
                desc = str(parsed_args.get("description") or "执行 TypeScript 工具编排程序")
                exec_res = execute_typescript_ptc(
                    code=code_src,
                    description=desc,
                    registry=registry,
                )
                returned_chars = len(exec_res.output_for_model)
                total_tool_return_chars_to_model += returned_chars

                block_sub_calls = []
                for sc in exec_res.sub_calls:
                    actual_business_tool_calls += 1
                    total_raw_tool_output_chars += sc.raw_result_chars
                    canonical_results.append(sc.summary)
                    sc_dict = asdict(sc)
                    block_sub_calls.append(sc_dict)
                    tool_events.append({
                        "turn": turn,
                        "call_id": f"{tc_id}:{sc.call_id}",
                        "kind": "ptc-dispatch",
                        "tool_name": sc.tool_name,
                        "arguments": sc.arguments,
                        "ok": sc.ok,
                        "elapsed_seconds": sc.elapsed_seconds,
                        "raw_result_chars": sc.raw_result_chars,
                        "returned_to_model_chars": 0,
                        "artifact_path": sc.artifact_path,
                        "summary": sc.summary,
                    })

                ptc_blocks.append({
                    "turn": turn,
                    "call_id": tc_id,
                    "description": desc,
                    "code": code_src,
                    "ok": exec_res.ok,
                    "error": exec_res.error,
                    "elapsed_seconds": exec_res.elapsed_seconds,
                    "sub_call_count": len(block_sub_calls),
                    "sub_calls": block_sub_calls,
                    "returned_to_model_chars": returned_chars,
                    "output_for_model": exec_res.output_for_model,
                    "return_value": exec_res.return_value,
                    "inspected": exec_res.inspected,
                    "logs": exec_res.logs,
                })
                messages.append({
                    "role": "tool",
                    "tool_call_id": tc_id,
                    "content": exec_res.output_for_model,
                })
    else:
        stop_reason = "max_turns_reached"

    elapsed_total = round(time.perf_counter() - started, 4)

    # Persist append-only trace & full run record
    trace_path = run_dir / "trace.jsonl"
    with trace_path.open("w", encoding="utf-8") as fh:
        for ev in rounds:
            fh.write(json.dumps({"event": "llm_round", **ev}, ensure_ascii=False) + "\n")
        for ev in tool_events:
            fh.write(json.dumps({"event": "tool_dispatch", **ev}, ensure_ascii=False) + "\n")
        for blk in ptc_blocks:
            fh.write(json.dumps({"event": "ptc_run_code", **blk}, ensure_ascii=False) + "\n")

    record: dict[str, Any] = {
        "run_id": rid,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "mode": mode,
        "scope": scope,
        "prompt": cleaned_prompt,
        "model": actual_model,
        "parameters": {
            "temperature": temperature,
            "max_tokens": max_tokens,
            "thinking": "disabled",
        },
        "stop_reason": stop_reason,
        "elapsed_seconds": elapsed_total,
        "llm_request_count": len(rounds),
        "actual_tool_call_count": actual_business_tool_calls,
        "ptc_run_code_count": len(ptc_blocks),
        "token_usage": totals,
        "context_profile": {
            "system_prompt_chars": system_chars,
            "tool_schema_chars": tool_schema_chars,
            "raw_tool_output_chars": total_raw_tool_output_chars,
            "returned_to_model_chars": total_tool_return_chars_to_model,
            "context_compression_ratio": (
                round(1.0 - (total_tool_return_chars_to_model / total_raw_tool_output_chars), 4)
                if total_raw_tool_output_chars > 0
                else 0.0
            ),
        },
        "rounds": rounds,
        "tool_events": tool_events,
        "ptc_blocks": ptc_blocks,
        "canonical_results": canonical_results,
        "answer": final_answer,
        "trace_path": str(trace_path),
        "artifact_dir": str(artifact_dir),
    }
    write_json(run_dir / "run.json", record)
    return record


def verify_consistency(standard_run: dict[str, Any], ptc_run: dict[str, Any]) -> dict[str, Any]:
    """Compare canonical tool outcomes between Standard and PTC runs for exact consistency."""
    std_items = standard_run.get("canonical_results") or []
    ptc_items = ptc_run.get("canonical_results") or []

    def _index_by_key(items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        indexed: dict[str, dict[str, Any]] = {}
        for idx, item in enumerate(items):
            key = f"{item.get('tool', '')}:{item.get('genre', idx)}"
            indexed[key] = item
        return indexed

    std_map = _index_by_key(std_items)
    ptc_map = _index_by_key(ptc_items)

    mismatches: list[str] = []
    if len(std_items) != len(ptc_items):
        mismatches.append(f"实际业务工具调用次数不一致（标准模式 {len(std_items)} 次 vs PTC 模式 {len(ptc_items)} 次）")

    all_keys = sorted(set(std_map.keys()) | set(ptc_map.keys()))
    for key in all_keys:
        if key not in std_map:
            mismatches.append(f"标准模式缺少 {key}")
            continue
        if key not in ptc_map:
            mismatches.append(f"PTC 模式缺少 {key}")
            continue
        if std_map[key] != ptc_map[key]:
            mismatches.append(f"{key} 指标不一致")

    return {
        "consistent": len(mismatches) == 0 and len(std_items) > 0,
        "checked_items": len(all_keys),
        "standard_calls": len(std_items),
        "ptc_calls": len(ptc_items),
        "mismatches": mismatches,
    }


def run_comparison(
    prompt: str,
    *,
    scope: Literal["pca", "kmeans", "genre_all", "platform"] = "pca",
    label: str | None = None,
    scenario_id: str | None = None,
    modes: tuple[Literal["standard", "ptc"], ...] = ("standard", "ptc"),
    temperature: float = DEFAULT_TEMPERATURE,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    llm_caller=call_llm_with_usage,
) -> dict[str, Any]:
    """Run Standard and/or PTC modes on the exact same prompt and persist a comparison record."""
    comp_id = f"cmp_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}_{uuid.uuid4().hex[:8]}"
    runs: dict[str, dict[str, Any]] = {}
    for mode in modes:
        runs[mode] = run_agent_mode(
            prompt,
            mode=mode,
            scope=scope,
            temperature=temperature,
            max_tokens=max_tokens,
            llm_caller=llm_caller,
        )

    std = runs.get("standard")
    ptc = runs.get("ptc")

    comparison_metrics: dict[str, Any] = {}
    consistency: dict[str, Any] | None = None
    if std and ptc:
        s_tok = std["token_usage"]
        p_tok = ptc["token_usage"]

        def _delta(std_val: int, ptc_val: int) -> dict[str, Any]:
            saved = std_val - ptc_val
            pct = round((saved / std_val) * 100.0, 2) if std_val > 0 else 0.0
            return {"standard": std_val, "ptc": ptc_val, "saved": saved, "saving_pct": pct}

        comparison_metrics = {
            "prompt_tokens": _delta(s_tok["prompt_tokens"], p_tok["prompt_tokens"]),
            "completion_tokens": _delta(s_tok["completion_tokens"], p_tok["completion_tokens"]),
            "total_tokens": _delta(s_tok["total_tokens"], p_tok["total_tokens"]),
            "llm_requests": {
                "standard": std["llm_request_count"],
                "ptc": ptc["llm_request_count"],
                "saved": std["llm_request_count"] - ptc["llm_request_count"],
            },
            "actual_tool_calls": {
                "standard": std["actual_tool_call_count"],
                "ptc": ptc["actual_tool_call_count"],
            },
            "returned_chars_to_model": _delta(
                std["context_profile"]["returned_to_model_chars"],
                ptc["context_profile"]["returned_to_model_chars"],
            ),
            "elapsed_seconds": {
                "standard": std["elapsed_seconds"],
                "ptc": ptc["elapsed_seconds"],
            },
        }
        consistency = verify_consistency(std, ptc)

    record = {
        "comparison_id": comp_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "label": (label or prompt.strip()[:28]).strip(),
        "scenario_id": scenario_id,
        "scope": scope,
        "prompt": prompt.strip(),
        "model": (std or ptc or {}).get("model", ""),
        "parameters": {
            "temperature": temperature,
            "max_tokens": max_tokens,
            "thinking": "disabled",
        },
        "modes_executed": list(modes),
        "metrics": comparison_metrics,
        "consistency": consistency,
        "runs": runs,
    }
    comparisons_dir().mkdir(parents=True, exist_ok=True)
    write_json(comparisons_dir() / f"{comp_id}.json", record)
    return record


def list_comparisons(limit: int = 40) -> list[dict[str, Any]]:
    directory = comparisons_dir()
    if not directory.is_dir():
        return []
    files = sorted(directory.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    items: list[dict[str, Any]] = []
    for path in files[:limit]:
        try:
            data = read_json(path)
        except (OSError, ValueError):
            continue
        metrics = data.get("metrics") or {}
        tot = metrics.get("total_tokens") or {}
        items.append({
            "comparison_id": data.get("comparison_id", path.stem),
            "created_at": data.get("created_at"),
            "label": data.get("label") or "",
            "scenario_id": data.get("scenario_id"),
            "scope": data.get("scope"),
            "model": data.get("model"),
            "modes_executed": data.get("modes_executed") or [],
            "standard_total_tokens": tot.get("standard"),
            "ptc_total_tokens": tot.get("ptc"),
            "saving_pct": tot.get("saving_pct"),
            "consistent": (data.get("consistency") or {}).get("consistent"),
        })
    return items


def read_comparison(comparison_id: str) -> dict[str, Any]:
    path = comparisons_dir() / f"{comparison_id}.json"
    if not path.is_file():
        raise FileNotFoundError(f"对照记录不存在：{comparison_id}")
    return read_json(path)
