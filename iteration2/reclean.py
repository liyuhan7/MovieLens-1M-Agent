"""Re-run iteration-one Hadoop MapReduce cleaning on the supplied raw ml-1m data.

The Windows Hadoop local runner needs ASCII paths. Only temporary MapReduce files
are staged outside the project; the cleaned tables and report stay in source/.
"""
import json
import hashlib
import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
RAW = HERE.parents[1] / "ml-1m" / "ml-1m"
STAGE = Path("D:/ml1m-iter2-work") / ("run-" + uuid.uuid4().hex[:8])
HADOOP = Path("D:/ml1m-hadoop/hadoop-3.3.6")
JAVA = Path("D:/ml1m-java")


class WindowsHadoopExecutor:
    def __init__(self):
        self.jobs = []
        self.input_version = "unregistered"
        (STAGE / "jobs").mkdir(parents=True, exist_ok=True)
        (HERE / "logs").mkdir(exist_ok=True)
        if not (HADOOP / "bin/hadoop.cmd").is_file():
            raise RuntimeError("Hadoop 3.3.6 Windows local runtime is unavailable")
        shutil.copy2(HERE / "hadoop-clean.jar", STAGE / "iter1.jar")
        env = os.environ.copy()
        env["HADOOP_HOME"] = str(HADOOP)
        env["JAVA_HOME"] = str(JAVA)
        self.classpath = subprocess.check_output(
            [str(HADOOP / "bin/hadoop.cmd"), "classpath", "--glob"],
            env=env, text=True).strip()

    def run(self, stage, input_path, *, refs=(), encoding="ISO-8859-1", name=None):
        name = name or stage
        local_input = STAGE / "jobs" / f"{name}-input.dat"
        shutil.copyfile(input_path, local_input)
        local_refs = []
        for i, ref in enumerate(refs):
            target = STAGE / "jobs" / f"{name}-{'users' if i == 0 else 'movies'}.txt"
            shutil.copyfile(ref, target)
            local_refs.append(target)
        output = STAGE / "jobs" / name
        if output.exists():
            raise FileExistsError(f"Hadoop output already exists: {output}")
        args = [str(JAVA / "bin/java.exe"), "-cp", str(STAGE / "iter1.jar") + ";" + self.classpath,
                "mliter1.IterationOne", f"-Dml.input.encoding={encoding}",
                f"-Dml.input.version={self.input_version}",
                "-Dmapreduce.framework.name=local", "-Dmapreduce.job.reduces=1"]
        if local_refs:
            args += ["-files", ",".join(p.as_uri() for p in local_refs)]
        args += [stage, str(local_input), str(output)]
        env = os.environ.copy()
        env["HADOOP_HOME"] = str(HADOOP)
        env["JAVA_HOME"] = str(JAVA)
        env["PATH"] = str(HADOOP / "bin") + os.pathsep + env.get("PATH", "")
        print(f"Hadoop MapReduce: {name}", flush=True)
        result = subprocess.run(args, cwd=STAGE, env=env, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                errors="replace", timeout=7200)
        log = HERE / "logs" / f"{name}.log"
        log.write_text(result.stdout, encoding="utf-8")
        job = {"stage": name, "job_name": stage, "mode": "local",
               "exit_code": result.returncode, "log": str(log)}
        for line in result.stdout.splitlines():
            if line.startswith("ML_JOB "):
                job.update(json.loads(line[7:]))
        self.jobs.append(job)
        if result.returncode or not (output / "_SUCCESS").is_file():
            raise RuntimeError(f"Hadoop stage {name} failed; see {log}: {result.stdout[-1000:]}")
        return output


def main():
    for table in ("ratings", "users", "movies"):
        if not (RAW / f"{table}.dat").is_file():
            raise FileNotFoundError(RAW / f"{table}.dat")
    sys.path.insert(0, str(ROOT))
    from pipeline.run_pipeline import pipeline
    report = pipeline(tag="iteration2-clean-" + uuid.uuid4().hex[:8], raw={t: RAW / f"{t}.dat"
                       for t in ("ratings", "users", "movies")},
                       executor=WindowsHadoopExecutor(), register=False)
    if report["row_change"]["ratings"]["clean"] < 900000:
        raise RuntimeError("清洗结果异常：有效评分不足 90 万条；拒绝登记为迭代二输入")
    source = HERE / "source"
    source.mkdir(exist_ok=True)
    hashes = {}
    for table in ("ratings", "users", "movies"):
        shutil.copy2(report["cleaned_paths"][table], source / f"{table}.dat")
        hashes[table] = hashlib.sha256((source / f"{table}.dat").read_bytes()).hexdigest()
    report["cleaned_sha256"] = hashes
    (source / "iteration1-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: report[k] for k in
                      ("run_id", "output_data_version", "row_change", "split")},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
