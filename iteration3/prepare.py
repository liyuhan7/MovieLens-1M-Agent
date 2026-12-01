"""Rebuild the matching upstream artifacts without modifying iteration 2 files."""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import uuid
from pathlib import Path

from iteration2 import train
from pipeline import run_pipeline

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "outputs" / "iteration3"
T1 = train.T1
TABLES = ("ratings", "users", "movies")


class LocalHadoop:
    def __init__(self, runtime, java):
        self.runtime = runtime.resolve()
        self.java = java.resolve()
        if not self.java.is_file() or not list((runtime / "jars").glob("hadoop-client-api-*.jar")):
            raise RuntimeError("Java or the Hadoop local runtime is missing")
        self.work = self.runtime / "work" / uuid.uuid4().hex
        self.work.mkdir(parents=True)
        self.jar = self.work / "iteration1.jar"
        shutil.copy2(ROOT / "iteration2" / "hadoop-clean.jar", self.jar)
        self.jobs = []
        self.input_version = None

    def run(self, stage, input_path, *, refs=(), encoding="ISO-8859-1", name=None):
        name = name or stage
        local_input = self.work / (name + "-input.dat")
        shutil.copyfile(input_path, local_input)
        local_refs = []
        for i, ref in enumerate(refs):
            table = ("users", "movies")[i]
            copy = self.work / f"{name}-{table}.txt"
            shutil.copyfile(ref, copy)
            local_refs.append(copy.as_uri())
        output = self.work / name
        native_bin = self.runtime / "bin"
        env = dict(os.environ, HADOOP_HOME=str(self.runtime))
        env["PATH"] = str(native_bin) + os.pathsep + env.get("PATH", "")
        jars = os.pathsep.join([str(self.jar), str(self.runtime / "jars" / "*")])
        args = [
            str(self.java), "-Xmx2g", f"-Djava.library.path={native_bin}",
            f"-Dhadoop.home.dir={self.runtime}", "-Dorg.slf4j.simpleLogger.defaultLogLevel=warn",
            "-cp", jars, "mliter1.IterationOne", f"-Dml.input.encoding={encoding}",
            f"-Dml.input.version={self.input_version}", "-Dmapreduce.framework.name=local",
            "-Dmapreduce.job.reduces=1",
        ]
        if local_refs:
            args += ["-files", ",".join(local_refs)]
        args += [stage, str(local_input), str(output)]
        log = self.work / (name + ".log")
        with log.open("wb") as stream:
            result = subprocess.run(args, cwd=self.work, env=env, stdout=stream,
                                    stderr=subprocess.STDOUT, timeout=1800)
        metadata = {"stage": name, "job_name": stage, "mode": "local",
                    "exit_code": result.returncode, "log": str(log)}
        for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("ML_JOB "):
                metadata.update(json.loads(line[7:]))
        self.jobs.append(metadata)
        if result.returncode or not (output / "_SUCCESS").is_file():
            raise RuntimeError(f"Hadoop {name} failed. Read {log}")
        return output


def audit_r7(report):
    """Hadoop emitted these dropped rows after validation and normalization."""
    discarded = {}
    count = 0
    for record in run_pipeline.dispositions(report["disposition_paths"]["ratings"]):
        if record["stream"] != "log" or record["rule"] != "R7":
            continue
        user, movie, _, timestamp = map(int, record["payload"].split("::"))
        count += 1
        if timestamp <= T1:
            key = (user, movie)
            prior = discarded.get(key)
            rank = (timestamp, -record["seq"])
            if prior is None or rank > prior[0]:
                discarded[key] = (rank, record["payload"])
    crossing = {}
    with Path(report["cleaned_paths"]["ratings"]).open(encoding="utf-8") as stream:
        for line in stream:
            user, movie, _, timestamp = map(int, line.split("::"))
            key = (user, movie)
            if timestamp > T1 and key in discarded:
                crossing[key] = discarded[key][1]
    return {"dropped": count, "cross_t1_pairs": len(crossing)}, crossing


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, default=ROOT.parent / "ml-1m" / "ml-1m")
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--java", type=Path, required=True)
    args = parser.parse_args()
    upstream = WORK / "upstream"
    source, artifact = upstream / "source", upstream / "artifacts"
    source.mkdir(parents=True, exist_ok=True)
    raw = {k: args.raw / f"{k}.dat" for k in TABLES}
    runner = LocalHadoop(args.runtime, args.java)
    # The governed runner expects this path for execution identity.
    build = ROOT / "hadoop" / "build" / "iter1.jar"
    build.parent.mkdir(parents=True, exist_ok=True)
    if not build.exists():
        shutil.copy2(runner.jar, build)
    if digest(build) != digest(runner.jar):
        raise RuntimeError("hadoop/build/iter1.jar does not match the committed iteration 2 JAR")
    report = run_pipeline.pipeline(tag="iteration3-replay-" + uuid.uuid4().hex[:8],
                                   raw=raw, executor=runner, register=False)
    if report["row_change"]["ratings"]["clean"] < 900000:
        raise RuntimeError("Hadoop cleanup produced fewer than 900,000 ratings; upstream files were not replaced")
    audit, recovered = audit_r7(report)
    print("R7 audit:", audit, flush=True)
    for name in TABLES:
        shutil.copy2(report["cleaned_paths"][name], source / f"{name}.dat")
    report["r7_time_audit"] = audit
    if recovered:
        # Keep the original Hadoop cleanup report and generate a distinctly
        # versioned training input. Recovered rows were valid before the R7 reducer.
        original_report = source / "hadoop-replay-report.json"
        original_report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        with (source / "ratings.dat").open("a", encoding="utf-8", newline="\n") as stream:
            for key in sorted(recovered):
                stream.write(recovered[key] + "\n")
        report["output_data_version"] += "-r7-train"
        report["rule_version"] += "+r7-train-recovery"
        report["split"]["train"] += len(recovered)
        report["row_change"]["ratings"]["clean"] += len(recovered)
        report["row_change"]["ratings"]["removed"] -= len(recovered)
        report["quality_report"] = original_report.name
        report["quality_scope"] = "original Hadoop output before training-only R7 recovery"
    report["cleaned_sha256"] = {name: digest(source / f"{name}.dat") for name in TABLES}
    (source / "iteration1-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    train.SOURCE, train.OUTPUT = source, artifact
    train.main()


if __name__ == "__main__":
    main()
