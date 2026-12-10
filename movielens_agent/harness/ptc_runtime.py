"""Node 24 sandboxed TypeScript PTC runtime with NDJSON-RPC host tool bridging."""
from __future__ import annotations

import json
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from movielens_agent.harness.tools import ToolSpec, summarize_tool_report_for_check

RUNNER_SCRIPT = Path(__file__).resolve().parent / "ptc_runner.mjs"
DEFAULT_MAX_HEAP_MB = 512
DEFAULT_TIMEOUT_SEC = 180
DEFAULT_OUTPUT_BUDGET_CHARS = 24000


@dataclass
class PtcSubCall:
    call_id: int
    tool_name: str
    arguments: dict[str, Any]
    ok: bool
    elapsed_seconds: float
    raw_result_chars: int
    summary: dict[str, Any]
    artifact_path: str | None = None
    error: str | None = None


@dataclass
class PtcExecutionResult:
    ok: bool
    description: str
    code: str
    output_for_model: str
    return_value: Any = None
    inspected: list[Any] = field(default_factory=list)
    logs: list[str] = field(default_factory=list)
    sub_calls: list[PtcSubCall] = field(default_factory=list)
    elapsed_seconds: float = 0.0
    error: str | None = None


def _node_executable() -> str:
    node = shutil.which("node")
    if not node:
        raise RuntimeError("未找到 Node.js 可执行文件，无法运行 TypeScript PTC 沙箱")
    return node


def _format_output_for_model(
    *,
    ok: bool,
    return_value: Any,
    inspected: list[Any],
    logs: list[str],
    error: str | None,
    budget_chars: int = DEFAULT_OUTPUT_BUDGET_CHARS,
) -> str:
    payload: dict[str, Any] = {"ok": ok}
    if return_value is not None:
        payload["returnValue"] = return_value
    if inspected:
        payload["inspected"] = inspected
    if logs:
        payload["logs"] = logs
    if error:
        payload["error"] = error
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    if len(text) > budget_chars:
        return text[: budget_chars - 64] + f"... [OUTPUT TRUNCATED AT {budget_chars} CHARS]"
    return text


def execute_typescript_ptc(
    *,
    code: str,
    description: str,
    registry: dict[str, ToolSpec],
    timeout_seconds: int = DEFAULT_TIMEOUT_SEC,
    max_heap_mb: int = DEFAULT_MAX_HEAP_MB,
    output_budget_chars: int = DEFAULT_OUTPUT_BUDGET_CHARS,
) -> PtcExecutionResult:
    """Execute model-authored TypeScript program in Node 24 VM and bridge tool calls to host registry."""
    started = time.perf_counter()
    node = _node_executable()
    proc = subprocess.Popen(
        [node, "--no-warnings", f"--max-old-space-size={max_heap_mb}", str(RUNNER_SCRIPT)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        bufsize=1,
    )
    assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None

    sub_calls: list[PtcSubCall] = []
    done_msg: dict[str, Any] | None = None
    runtime_error: str | None = None

    try:
        init_payload = {
            "type": "exec",
            "code": code,
            "toolNames": list(registry.keys()),
        }
        proc.stdin.write(json.dumps(init_payload, ensure_ascii=False) + "\n")
        proc.stdin.flush()

        while True:
            if time.perf_counter() - started > timeout_seconds:
                runtime_error = f"PTC 程序执行超时（超过 {timeout_seconds} 秒）"
                proc.kill()
                break

            line = proc.stdout.readline()
            if not line:
                break
            stripped = line.strip()
            if not stripped:
                continue
            try:
                msg = json.loads(stripped)
            except ValueError:
                continue

            msg_type = msg.get("type")
            if msg_type == "tool_call":
                call_id = int(msg.get("callId", 0))
                tool_name = str(msg.get("name", ""))
                tool_args = msg.get("args") if isinstance(msg.get("args"), dict) else {}
                spec = registry.get(tool_name)
                call_start = time.perf_counter()
                if spec is None:
                    err_text = f"未注册的工具：{tool_name}"
                    sub_calls.append(
                        PtcSubCall(
                            call_id=call_id,
                            tool_name=tool_name,
                            arguments=tool_args,
                            ok=False,
                            elapsed_seconds=round(time.perf_counter() - call_start, 4),
                            raw_result_chars=0,
                            summary={"tool": tool_name, "status": "FAILED", "reason": err_text},
                            error=err_text,
                        )
                    )
                    reply = {"type": "tool_result", "callId": call_id, "ok": False, "code": "UNKNOWN_TOOL", "error": err_text}
                else:
                    try:
                        raw_result = spec.handler(tool_args)
                        raw_serialized = json.dumps(raw_result, ensure_ascii=False, separators=(",", ":"))
                        sub_calls.append(
                            PtcSubCall(
                                call_id=call_id,
                                tool_name=tool_name,
                                arguments=tool_args,
                                ok=raw_result.get("status", "SUCCESS") == "SUCCESS",
                                elapsed_seconds=round(time.perf_counter() - call_start, 4),
                                raw_result_chars=len(raw_serialized),
                                summary=summarize_tool_report_for_check(tool_name, raw_result),
                                artifact_path=raw_result.get("artifact_path"),
                                error=raw_result.get("reason") if raw_result.get("status") == "FAILED" else None,
                            )
                        )
                        reply = {"type": "tool_result", "callId": call_id, "ok": True, "result": raw_result}
                    except Exception as exc:
                        err_text = f"{type(exc).__name__}: {exc}"
                        sub_calls.append(
                            PtcSubCall(
                                call_id=call_id,
                                tool_name=tool_name,
                                arguments=tool_args,
                                ok=False,
                                elapsed_seconds=round(time.perf_counter() - call_start, 4),
                                raw_result_chars=0,
                                summary={"tool": tool_name, "status": "FAILED", "reason": err_text},
                                error=err_text,
                            )
                        )
                        reply = {"type": "tool_result", "callId": call_id, "ok": False, "code": "EXECUTION_ERROR", "error": err_text}

                proc.stdin.write(json.dumps(reply, ensure_ascii=False) + "\n")
                proc.stdin.flush()

            elif msg_type == "done":
                done_msg = msg
                break

        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
    finally:
        for stream in (proc.stdin, proc.stdout):
            try:
                stream.close()
            except OSError:
                pass
        stderr_text = ""
        try:
            stderr_text = proc.stderr.read().strip()
            proc.stderr.close()
        except OSError:
            pass

    elapsed = round(time.perf_counter() - started, 4)

    if runtime_error:
        return PtcExecutionResult(
            ok=False,
            description=description,
            code=code,
            output_for_model=_format_output_for_model(
                ok=False,
                return_value=None,
                inspected=[],
                logs=[],
                error=runtime_error,
                budget_chars=output_budget_chars,
            ),
            sub_calls=sub_calls,
            elapsed_seconds=elapsed,
            error=runtime_error,
        )

    if done_msg is None:
        err = stderr_text or f"PTC 进程异常退出（exit={proc.returncode}）"
        return PtcExecutionResult(
            ok=False,
            description=description,
            code=code,
            output_for_model=_format_output_for_model(
                ok=False,
                return_value=None,
                inspected=[],
                logs=[],
                error=err,
                budget_chars=output_budget_chars,
            ),
            sub_calls=sub_calls,
            elapsed_seconds=elapsed,
            error=err,
        )

    ok = bool(done_msg.get("ok"))
    ret_val = done_msg.get("returnValue")
    inspected = done_msg.get("inspected") or []
    logs = done_msg.get("logs") or []
    err = done_msg.get("error")

    return PtcExecutionResult(
        ok=ok,
        description=description,
        code=code,
        output_for_model=_format_output_for_model(
            ok=ok,
            return_value=ret_val,
            inspected=inspected,
            logs=logs,
            error=err,
            budget_chars=output_budget_chars,
        ),
        return_value=ret_val,
        inspected=inspected,
        logs=logs,
        sub_calls=sub_calls,
        elapsed_seconds=elapsed,
        error=err,
    )
