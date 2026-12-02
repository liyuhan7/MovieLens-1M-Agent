"""Hadoop MapReduce cleaning runner, R7 cross-T1 audit, report verification, and samples."""
from __future__ import annotations

import argparse
import base64
import json
import os
import shutil
import subprocess
import uuid
from pathlib import Path
from typing import Any, Literal

import pandas as pd

from movielens_agent.config import (
    AGE_LABELS,
    OCCUPATION_LABELS,
    ROOT,
    RULE_LABELS,
    T1,
    T2,
    TABLES,
    cleaning_dir,
    hadoop_runtime,
    java_exe,
)
from movielens_agent.provenance import ServiceUnavailable, read_json, sha256, write_json
from pipeline import run_pipeline


class LocalHadoopExecutor:
    """Execute the MapReduce JAR in Hadoop 3.3.6 local mode using a clean ASCII staging dir."""

    def __init__(self, runtime: Path, java: Path):
        self.runtime = runtime.resolve()
        self.java = java.resolve()
        if not self.java.is_file() or not list((self.runtime / "jars").glob("hadoop-client-api-*.jar")):
            raise RuntimeError("Java 或 Hadoop 本地客户端依赖缺失")
        self.work = self.runtime / "work" / uuid.uuid4().hex
        self.work.mkdir(parents=True)
        jar_source = ROOT / "hadoop" / "build" / "iter1.jar"
        if not jar_source.is_file():
            raise RuntimeError(f"缺少 MapReduce 构建产物：{jar_source}，请先运行 .\\hadoop\\build.ps1")
        self.jar = self.work / "movielens-clean.jar"
        shutil.copy2(jar_source, self.jar)
        self.jobs: list[dict[str, Any]] = []
        self.input_version: str | None = None

    def run(self, stage: str, input_path: Path, *, refs=(), encoding: str = "ISO-8859-1", name: str | None = None) -> Path:
        name = name or stage
        local_input = self.work / f"{name}-input.dat"
        shutil.copyfile(input_path, local_input)
        local_refs = []
        for idx, ref in enumerate(refs):
            table = ("users", "movies")[idx]
            copy = self.work / f"{name}-{table}.txt"
            shutil.copyfile(ref, copy)
            local_refs.append(copy.as_uri())
        output = self.work / name
        native_bin = self.runtime / "bin"
        env = dict(os.environ, HADOOP_HOME=str(self.runtime))
        env["PATH"] = str(native_bin) + os.pathsep + env.get("PATH", "")
        jars = os.pathsep.join([str(self.jar), str(self.runtime / "jars" / "*")])
        args = [
            str(self.java),
            "-Xmx2g",
            f"-Djava.library.path={native_bin}",
            f"-Dhadoop.home.dir={self.runtime}",
            "-Dorg.slf4j.simpleLogger.defaultLogLevel=warn",
            "-cp",
            jars,
            "mliter1.IterationOne",
            f"-Dml.input.encoding={encoding}",
            f"-Dml.input.version={self.input_version}",
            "-Dmapreduce.framework.name=local",
            "-Dmapreduce.job.reduces=1",
        ]
        if local_refs:
            args += ["-files", ",".join(local_refs)]
        args += [stage, str(local_input), str(output)]
        log = self.work / f"{name}.log"
        with log.open("wb") as stream:
            result = subprocess.run(args, cwd=self.work, env=env, stdout=stream, stderr=subprocess.STDOUT, timeout=1800)
        metadata: dict[str, Any] = {
            "stage": name,
            "job_name": stage,
            "mode": "local",
            "exit_code": result.returncode,
            "log": str(log),
        }
        for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("ML_JOB "):
                metadata.update(json.loads(line[7:]))
        self.jobs.append(metadata)
        if result.returncode or not (output / "_SUCCESS").is_file():
            raise RuntimeError(f"Hadoop 作业 {name} 失败，详见日志 {log}")
        return output


def audit_r7(report: dict[str, Any]) -> tuple[dict[str, int], dict[tuple[int, int], str]]:
    """Audit R7 deduplication log for any training-period rating overwritten by a post-T1 rating."""
    discarded: dict[tuple[int, int], tuple[tuple[int, int], str]] = {}
    dropped = 0
    for record in run_pipeline.dispositions(report["disposition_paths"]["ratings"]):
        if record["stream"] != "log" or record["rule"] != "R7":
            continue
        user, movie, _, timestamp = map(int, record["payload"].split("::"))
        dropped += 1
        if timestamp <= T1:
            key = (user, movie)
            rank = (timestamp, -record["seq"])
            prior = discarded.get(key)
            if prior is None or rank > prior[0]:
                discarded[key] = (rank, record["payload"])
    crossing: dict[tuple[int, int], str] = {}
    with Path(report["cleaned_paths"]["ratings"]).open(encoding="utf-8") as stream:
        for line in stream:
            user, movie, _, timestamp = map(int, line.split("::"))
            key = (user, movie)
            if timestamp > T1 and key in discarded:
                crossing[key] = discarded[key][1]
    return {"dropped": dropped, "cross_t1_pairs": len(crossing)}, crossing


def run_cleaning(raw_dir: Path | None = None, runtime: Path | None = None, java: Path | None = None) -> dict[str, Any]:
    """Run Hadoop MapReduce cleaning & five-dimension scoring into outputs/workspace/cleaning."""
    runtime = runtime or hadoop_runtime()
    java = java or java_exe()
    if raw_dir is None:
        raw_dir = Path(os.environ["ML_RAW_DATA"]) if os.environ.get("ML_RAW_DATA") else None
        if raw_dir is None:
            sibling = ROOT.parent / "ml-1m" / "ml-1m"
            raw_dir = sibling if sibling.is_dir() else ROOT / "data"
    raw = {t: raw_dir / f"{t}.dat" for t in TABLES}
    for path in raw.values():
        if not path.is_file():
            raise FileNotFoundError(f"缺少原始数据文件：{path}")

    target_dir = cleaning_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    executor = LocalHadoopExecutor(runtime, java)
    report = run_pipeline.pipeline(
        tag="clean-" + uuid.uuid4().hex[:8],
        raw=raw,
        executor=executor,
        register=False,
    )
    if report["row_change"]["ratings"]["clean"] < 900000:
        raise RuntimeError("清洗结果异常：有效评分不足 90 万条，已拒绝登记")
    audit, recovered = audit_r7(report)
    for name in TABLES:
        shutil.copy2(report["cleaned_paths"][name], target_dir / f"{name}.dat")
    report["r7_time_audit"] = audit
    if recovered:
        write_json(target_dir / "hadoop-raw-report.json", report)
        with (target_dir / "ratings.dat").open("a", encoding="utf-8", newline="\n") as stream:
            for key in sorted(recovered):
                stream.write(recovered[key] + "\n")
        report["output_data_version"] += "-r7-train"
        report["rule_version"] += "+r7-train-recovery"
        report["split"]["train"] += len(recovered)
        report["row_change"]["ratings"]["clean"] += len(recovered)
        report["row_change"]["ratings"]["removed"] -= len(recovered)
    report["cleaned_sha256"] = {name: sha256(target_dir / f"{name}.dat") for name in TABLES}
    write_json(target_dir / "report.json", report)
    return report


def load_verified_tables(source_dir: Path | None = None) -> tuple[dict[str, Any], dict[str, pd.DataFrame]]:
    """Verify cleaning report, SHA-256 checksums, row counts, and temporal split, then load tables."""
    directory = source_dir or cleaning_dir()
    report_path = directory / "report.json"
    if not report_path.is_file():
        raise ServiceUnavailable("DATA_UNAVAILABLE", "缺少 Hadoop 数据清洗与质量评估报告")
    try:
        report = read_json(report_path)
    except (OSError, ValueError) as exc:
        raise ServiceUnavailable("DATA_UNAVAILABLE", "无法解析清洗评估报告") from exc

    schemas = {
        "ratings": (4, ["user_id", "movie_id", "rating", "timestamp"]),
        "users": (5, ["user_id", "gender", "age", "occupation", "zip"]),
        "movies": (3, ["movie_id", "title", "genres"]),
    }
    tables: dict[str, pd.DataFrame] = {}
    for name, (width, cols) in schemas.items():
        file_path = directory / f"{name}.dat"
        if not file_path.is_file():
            raise ServiceUnavailable("DATA_UNAVAILABLE", f"缺少清洗数据文件：{name}.dat")
        expected_hash = (report.get("cleaned_sha256") or {}).get(name)
        if not expected_hash or sha256(file_path) != expected_hash:
            raise ServiceUnavailable("VERSION_MISMATCH", f"清洗文件 {name}.dat 的 SHA-256 与报告不符")
        frame = pd.read_csv(
            file_path,
            sep="::",
            names=cols,
            engine="python",
            encoding="utf-8",
            dtype={"zip": str} if name == "users" else None,
        )
        if len(frame.columns) != width:
            raise ServiceUnavailable("DATA_UNAVAILABLE", f"清洗文件 {name}.dat 字段数异常")
        expected_rows = report["row_change"][name]["clean"]
        if len(frame) != expected_rows:
            raise ServiceUnavailable("VERSION_MISMATCH", f"{name} 实际 {len(frame)} 行，与报告 {expected_rows} 行不符")
        tables[name] = frame

    split = report["split"]
    if not (split["t1"].startswith("2002-01-01") and split["t2"].startswith("2002-07-01")):
        raise ServiceUnavailable("VERSION_MISMATCH", "时间边界 T1/T2 与系统契约不符")
    ratings = tables["ratings"]
    if len(ratings) < 900000:
        raise ServiceUnavailable("DATA_UNAVAILABLE", "有效清洗评分不足 90 万条")
    if (
        int((ratings.timestamp <= T1).sum()) != split["train"]
        or int(((ratings.timestamp > T1) & (ratings.timestamp <= T2)).sum()) != split["valid"]
        or int((ratings.timestamp > T2).sum()) != split["test"]
    ):
        raise ServiceUnavailable("VERSION_MISMATCH", "时间切分计数与清洗报告不符")
    return report, tables


def _parse_disposition_sample(raw_entry: str) -> dict[str, Any]:
    parts = raw_entry.split("|")
    rule = ""
    action = ""
    record_after = parts[-1] if parts else raw_entry
    raw_record = record_after
    offset = None
    encoded = None

    for part in parts:
        if "@" in part and len(part) > 40:
            off_str, b64 = part.split("@", 1)
            if off_str.isdigit():
                offset = int(off_str)
            encoded = b64
            break

    if len(parts) >= 4:
        if parts[1] in {"keep", "repair", "dedup", "isolate", "log"}:
            action, rule = parts[1], parts[2]
        elif parts[0] in RULE_LABELS:
            rule, action = parts[0], parts[1]

    if encoded:
        try:
            padded = encoded + "=" * (-len(encoded) % 4)
            meta = json.loads(base64.b64decode(padded).decode("utf-8", errors="replace"))
            raw_record = meta.get("raw_record", raw_record)
            events = meta.get("events") or []
            if events:
                last_evt = events[-1]
                rule = last_evt.get("rule", rule)
                action = last_evt.get("action", action)
                record_after = last_evt.get("after", record_after)
        except Exception:
            pass

    return {
        "rule": rule,
        "rule_label": RULE_LABELS.get(rule, rule or "规则处置"),
        "action": action or "log",
        "raw_record": raw_record,
        "after_record": record_after,
        "offset": offset,
    }


def _summarize_disposition(disposition: dict[str, Any]) -> dict[str, Any]:
    summary: dict[str, Any] = {}
    for table in TABLES:
        entry = disposition.get(table) or {}
        counts = entry.get("counts") or {}
        by_action = {"keep": 0, "repair": 0, "dedup": 0, "isolate": 0, "log": 0}
        by_rule = []
        for key, value in counts.items():
            action, rule = key.split(":", 1) if ":" in key else ("log", key)
            if action in by_action:
                by_action[action] += int(value)
            by_rule.append({
                "action": action,
                "rule": rule,
                "label": RULE_LABELS.get(rule, rule),
                "count": int(value),
            })
        by_rule.sort(key=lambda item: (-item["count"], item["rule"]))
        samples_raw = entry.get("samples") or {}
        parsed_samples = {
            bucket: [_parse_disposition_sample(s) for s in (samples_raw.get(bucket) or [])[:4]]
            for bucket in ("isolate", "log", "clean")
        }
        summary[table] = {"by_action": by_action, "by_rule": by_rule, "samples": parsed_samples}
    return summary


def inspect_cleaning() -> dict[str, Any]:
    """Validate cleaning outputs quickly (metadata + SHA-256) and return UI-ready summary."""
    directory = cleaning_dir()
    report_path = directory / "report.json"
    if not report_path.is_file():
        return {"status": "DATA_UNAVAILABLE", "reason": "缺少 Hadoop 数据清洗与质量评估报告"}
    try:
        report = read_json(report_path)
    except (OSError, ValueError):
        return {"status": "DATA_UNAVAILABLE", "reason": "无法读取 Hadoop 清洗评估报告"}

    hashes = report.get("cleaned_sha256") or {}
    for name in TABLES:
        table_path = directory / f"{name}.dat"
        if not table_path.is_file():
            return {"status": "DATA_UNAVAILABLE", "reason": f"缺少清洗数据文件：{name}.dat"}
        expected = hashes.get(name)
        if not expected or sha256(table_path) != expected:
            return {"status": "VERSION_MISMATCH", "reason": f"清洗数据文件 {name}.dat 与评估报告校验不一致"}

    jobs = report.get("jobs") or []
    return {
        "status": "READY",
        "data_version": report.get("output_data_version"),
        "source_run_id": report.get("run_id"),
        "input_data_version": report.get("input_data_version"),
        "rule_version": report.get("rule_version"),
        "metric_version": report.get("metric_version"),
        "execution_mode": report.get("execution_mode", "local"),
        "created_at": report.get("created_at"),
        "split": report.get("split"),
        "dataset_composite": report.get("dataset_composite"),
        "scores": report.get("scores"),
        "row_change": report.get("row_change"),
        "disposition": _summarize_disposition(report.get("disposition") or {}),
        "job_count": len(jobs),
        "jobs": [
            {
                "stage": item.get("stage"),
                "job_name": item.get("job_name"),
                "mode": item.get("mode"),
                "exit_code": item.get("exit_code"),
                "job_id": item.get("job_id"),
            }
            for item in jobs
        ],
        "r7_time_audit": report.get("r7_time_audit"),
        "limitations": report.get("limitations") or [],
    }


def read_cleaned_samples(table: Literal["ratings", "users", "movies"], limit: int = 8) -> list[dict[str, Any]]:
    state = inspect_cleaning()
    if state["status"] != "READY":
        raise ServiceUnavailable(state["status"], state.get("reason", "清洗数据不可用"))
    path = cleaning_dir() / f"{table}.dat"
    rows: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.rstrip("\r\n")
            if not line:
                continue
            parts = line.split("::")
            if table == "ratings" and len(parts) == 4:
                rows.append({
                    "user_id": int(parts[0]),
                    "movie_id": int(parts[1]),
                    "rating": int(parts[2]),
                    "timestamp": int(parts[3]),
                })
            elif table == "users" and len(parts) == 5:
                age = int(parts[2]) if parts[2].isdigit() else None
                occ = int(parts[3]) if parts[3].isdigit() else None
                rows.append({
                    "user_id": int(parts[0]),
                    "gender": parts[1] if parts[1] != "NULL" else "未填",
                    "age": AGE_LABELS.get(age, parts[2]),
                    "occupation": OCCUPATION_LABELS.get(occ, parts[3]),
                    "zip": parts[4],
                })
            elif table == "movies" and len(parts) == 3:
                rows.append({"movie_id": int(parts[0]), "title": parts[1], "genres": parts[2].split("|")})
            if len(rows) >= limit:
                break
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, default=None, help="原始 MovieLens 数据目录")
    parser.add_argument("--runtime", type=Path, default=None, help="Hadoop 本地客户端依赖目录")
    parser.add_argument("--java", type=Path, default=None, help="JDK 17 java.exe 路径")
    args = parser.parse_args()
    report = run_cleaning(raw_dir=args.raw, runtime=args.runtime, java=args.java)
    print(
        json.dumps(
            {k: report[k] for k in ("run_id", "output_data_version", "row_change", "split", "r7_time_audit")},
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
