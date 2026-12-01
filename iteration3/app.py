"""Iteration 3 routes on the existing MovieLens FastAPI application."""
import json
import os
import re
import sys
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Literal

from fastapi import HTTPException
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field, ValidationError, model_validator

from iteration3.algorithms import ALGORITHM_VERSION, ALGORITHMS, DEFAULTS, GraphTools
from iteration3.graph import (DEFAULT_UPSTREAM, EVAL_REPORT, GRAPH_FILE, GRAPH_REPORT,
                              ROOT, WORK, Unavailable, load_graph, read_json, sha256, write_json)

sys.path.insert(0, str(ROOT / "iteration2"))
from iteration2 import app as legacy
import llm_agent


app = legacy.app
UPSTREAM = Path(os.getenv("ML_ITER3_UPSTREAM", str(DEFAULT_UPSTREAM))).resolve()
legacy.SOURCE, legacy.OUTPUT = UPSTREAM / "source", UPSTREAM / "artifacts"
legacy.RUNS = legacy.OUTPUT / "runs"
RUNS = WORK / "runs"
TASKS = Literal["recommend", "community", "link"]
TITLES = {"content": "基于内容推荐", "item_item": "Item-Item 协同过滤", "kmeans": "K-Means",
          "agglomerative": "凝聚式层次聚类", "pagerank": "PageRank", "random_walk": "随机游走"}


class Query(BaseModel):
    task: TASKS
    algorithm: str | None = None
    question: str | None = Field(None, max_length=1200)
    user_id: int | None = Field(None, gt=0)
    movie_id: int | None = Field(None, gt=0)
    genre: str | None = Field(None, max_length=40)
    community_id: int | None = Field(None, ge=0)
    count: int = Field(10, ge=1, le=50)
    exclude_genres: list[str] = Field(default_factory=list, max_length=18)
    neighbors: int | None = Field(None, ge=5, le=60)
    communities: int | None = Field(None, ge=2, le=30)
    steps: int | None = Field(None, ge=1, le=30)
    damping: float | None = Field(None, ge=0.01, le=0.95)

    @model_validator(mode="after")
    def check_target(self):
        if self.task == "link" and sum(value is not None for value in (self.user_id, self.movie_id, self.genre)) > 1:
            raise ValueError("链接分析只能指定一个目标用户、电影或类型")
        if self.task == "community" and self.movie_id is not None and self.community_id is not None:
            raise ValueError("图挖掘只能指定一个目标电影或社区")
        if self.algorithm is not None and self.algorithm not in ALGORITHMS[self.task]:
            raise ValueError("该任务没有指定的算法")
        return self


class Followup(BaseModel):
    question: str = Field(min_length=1, max_length=1200)


def file_signatures(paths):
    return tuple((path.stat().st_mtime_ns, path.stat().st_size) for path in paths)


@lru_cache(maxsize=2)
def checked_tools(signature):
    report = read_json(GRAPH_REPORT)
    graph = load_graph()
    if report["status"] != "READY" or report != graph["report"]:
        raise Unavailable("VERSION_MISMATCH", "图谱文件与校验报告不一致")
    source, artifacts = UPSTREAM / "source", UPSTREAM / "artifacts"
    clean, model = read_json(source / "iteration1-report.json"), read_json(artifacts / "report.json")
    if (clean["output_data_version"] != report["data_version"] or clean["run_id"] != report["source_run_id"] or
            model["model_version"] != report["model_version"] or clean["split"] != report["split"] or
            model["split"] != report["split"] or model["input_data_version"] != report["data_version"] or
            sha256(artifacts / "models.joblib") != report["model_sha256"] or
            any(sha256(source / f"{name}.dat") != digest for name, digest in report["table_sha256"].items())):
        raise Unavailable("VERSION_MISMATCH", "已发布图谱与当前数据或模型不匹配")
    return GraphTools(graph)


def tools_ready():
    try:
        state = read_json(GRAPH_REPORT)
        if state["status"] != "READY":
            raise Unavailable(state["status"], state.get("reason", "构建尚未完成"))
        source, art = UPSTREAM / "source", UPSTREAM / "artifacts"
        return checked_tools(file_signatures([
            GRAPH_FILE, GRAPH_REPORT, source / "iteration1-report.json", art / "report.json",
            art / "models.joblib", *(source / f"{name}.dat" for name in ("ratings", "users", "movies")),
        ]))
    except FileNotFoundError as error:
        status = "GRAPH_NOT_READY" if not GRAPH_REPORT.is_file() else "DATA_UNAVAILABLE"
        raise Unavailable(status, f"缺少图谱或输入文件：{Path(error.filename).name}") from None
    except (OSError, EOFError, ValueError, KeyError) as error:
        if isinstance(error, Unavailable):
            raise
        raise Unavailable("GRAPH_VALIDATION_FAILED", "无法读取图谱或输入校验报告") from error


def active_evaluation(tools):
    if not EVAL_REPORT.is_file():
        return None
    report = read_json(EVAL_REPORT)
    return report if (report.get("graph_version") == tools.report["graph_version"] and
                      report.get("algorithm_version") == ALGORITHM_VERSION) else None


def graph_failure(error, *, status_code=409):
    return JSONResponse({"status": error.status, "reason": str(error)}, status_code=status_code)


def natural_parameters(query):
    fields = {
        "recommend": {"user_id": "integer", "count": "integer", "neighbors": "integer",
                      "exclude_genres": "array"},
        "community": {"movie_id": "integer", "community_id": "integer", "communities": "integer"},
        "link": {"movie_id": "integer", "user_id": "integer", "genre": "string", "count": "integer",
                 "steps": "integer", "damping": "number"},
    }[query.task]
    properties = {key: {"type": kind, **({"items": {"type": "string"}} if kind == "array" else {})}
                  for key, kind in fields.items()}
    allowed = ALGORITHMS[query.task]
    specifications = [llm_agent._tool(name + "_tool", TITLES[name], properties) for name in allowed]
    system = ("你负责选择 MovieLens 图谱工具。仅调用所给工具。没有指定算法时调用两个。"
              "仅填写用户明确提供的参数，不要编造 ID。类型使用 MovieLens 英文名称，"
              "例如恐怖片为 Horror、喜剧为 Comedy、动作片为 Action。需要但缺少 ID 时说明原因。")
    message, _, _ = llm_agent._chat([{"role": "system", "content": system},
                                    {"role": "user", "content": query.question}],
                                   tools=specifications, max_tokens=500)
    calls = {}
    for call in message.get("tool_calls") or []:
        try:
            fn = call["function"]
            name = fn["name"].removesuffix("_tool")
            arguments = json.loads(fn["arguments"])
            if name in allowed and isinstance(arguments, dict):
                calls[name] = {key: value for key, value in arguments.items() if key in fields}
        except (KeyError, TypeError, ValueError, AttributeError):
            raise Unavailable("INVALID_PARAMETER", "模型返回的工具参数无效") from None
    if not calls:
        raise Unavailable("INVALID_PARAMETER", (message.get("content") or "模型未选择工具")[:500])
    explicit = [name for name in allowed if (name in query.question.lower() or
                                            TITLES[name].lower() in query.question.lower())]
    selected = [query.algorithm] if query.algorithm else explicit or list(allowed)
    overrides = query.model_dump(exclude_unset=True, exclude={"task", "algorithm", "question"})
    common = next(iter(calls.values()))
    return {name: Query(task=query.task, **(calls.get(name, common) | overrides)) for name in selected}


def tool_options(query, algorithm, settings):
    if query.task == "recommend":
        if query.user_id is None:
            raise Unavailable("INVALID_PARAMETER", "推荐需要目标 UserID")
        return {"user_id": query.user_id, "count": query.count, "exclude_genres": query.exclude_genres,
                "neighbors": query.neighbors or settings["neighbors"]}
    if query.task == "community":
        return {"movie_id": query.movie_id, "community_id": query.community_id,
                "groups": query.communities or settings["communities"]}
    return {"count": query.count, "movie_id": query.movie_id, "user_id": query.user_id,
            "genre": query.genre, "steps": query.steps or settings["steps"],
            "damping": query.damping or settings["damping"]}


@app.get("/iteration3", name="graph_home", include_in_schema=False)
def frontend():
    return legacy.workspace_page(Path(__file__).with_name("index.html"), "graph_home")


@app.get("/iteration3/{asset}", include_in_schema=False)
def frontend_asset(asset: Literal["site.css", "site.js"]):
    return FileResponse(Path(__file__).with_name(asset))


@app.get("/api/graph/status")
def status():
    try:
        tools = tools_ready()
        return {**tools.report, "evaluation_ready": active_evaluation(tools) is not None,
                "agent_configured": llm_agent.configured()}
    except Unavailable as error:
        return {"status": error.status, "reason": str(error), "agent_configured": llm_agent.configured()}


@app.get("/api/graph/evaluation")
def evaluation():
    try:
        report = active_evaluation(tools_ready())
        if report is None:
            raise Unavailable("NOT_COMPLETED", "当前图谱的算法评价尚未生成")
        return report
    except Unavailable as error:
        return graph_failure(error)


@app.get("/api/graph/nodes/{kind}/{identifier}")
def node(kind: Literal["user", "movie", "genre"], identifier: str):
    try:
        tools = tools_ready()
        if kind == "genre":
            if identifier not in tools.graph["genre_names"]:
                raise Unavailable("UNKNOWN_ID", "类型不存在")
            pos = tools.graph["genre_names"].index(identifier)
            neighbors = tools.graph["genres"][:, [pos]].nonzero()[0][:12]
            return {"kind": kind, "genre": identifier, "movies": [tools.movie(i) for i in neighbors],
                    "provenance": tools.source("IN_GENRE")}
        if not re.fullmatch(r"[1-9][0-9]*", identifier):
            raise Unavailable("INVALID_PARAMETER", "ID 必须是正整数")
        position = tools.position(kind, int(identifier))
        if kind == "movie":
            row = tools.graph["projection"][position]
            neighbors = sorted(zip(row.indices, row.data), key=lambda item: (-item[1], item[0]))[:12]
            return {**tools.movie(position), "kind": kind, "related": [
                {**tools.movie(i), "weight": float(weight)} for i, weight in neighbors],
                "provenance": tools.source("Movie")}
        user_id = int(identifier)
        history = tools.graph["r_edges"].loc[tools.graph["r_edges"].user_id == user_id]
        history = history.nlargest(12, "timestamp")
        recorded = [{"movie": tools.movie(tools.movie_index[row.movie_id]), "rating": int(row.rating),
                     "timestamp": int(row.timestamp)} for row in history.itertuples()]
        attributes = tools.graph["users"].iloc[position].to_dict()
        attributes = {key: (None if value != value else value) for key, value in attributes.items()}
        derived = tools.graph["derived"]
        profile_index = derived["ids"].tolist().index(user_id)
        group_index = next((i for i, name in enumerate(derived["eligible_ids"]) if name == user_id), None)
        group = {key: int(values[group_index]) for key, values in derived["labels"].items()} if group_index is not None else {}
        coordinates = {key: values[group_index].tolist() for key, values in derived["coordinates"].items()} if group_index is not None else {}
        return {"kind": kind, "user_id": user_id, "attributes": attributes, "ratings": recorded,
                "analysis": {"groups": group, "coordinates": coordinates,
                             "profile": derived["profiles"][profile_index].tolist(),
                             "model_version": tools.report["model_version"],
                             "provenance": tools.source("user_analytics")},
                "provenance": tools.source("User"), "rating_provenance": tools.source("RATED")}
    except Unavailable as error:
        return graph_failure(error, status_code=404 if error.status == "UNKNOWN_ID" else 409)


@app.post("/api/graph/runs")
def run(query: Query):
    try:
        tools = tools_ready()
        report = active_evaluation(tools)
        settings = report["selected"] if report else DEFAULTS
        parameters = (natural_parameters(query) if query.question else
                      {algorithm: query for algorithm in ([query.algorithm] if query.algorithm else ALGORITHMS[query.task])})
        results = []
        for algorithm, arguments in parameters.items():
            try:
                unknown = set(arguments.exclude_genres).difference(tools.graph["genre_names"])
                if unknown:
                    raise Unavailable("INVALID_PARAMETER", "未知排除类型：" + "、".join(sorted(unknown)))
                result = tools.run(query.task, algorithm, **tool_options(arguments, algorithm, settings))
                result["evaluation"] = report["test"][query.task][algorithm] if report else None
            except Unavailable as error:
                result = {"algorithm": algorithm, "status": error.status, "reason": str(error)}
            results.append(result)
        completed = sum(result["status"] == "SUCCESS" for result in results)
        state = "SUCCESS" if completed == len(results) else "PARTIAL" if completed else results[0]["status"]
        record = {"run_id": uuid.uuid4().hex, "status": state, "graph_version": tools.report["graph_version"],
                  "task": query.task, "question": query.question, "results": results,
                  "evaluation_status": "SUCCESS" if report else "NOT_COMPLETED"}
        if query.task == "link" and completed == 2:
            sets = [{row["movie_id"] for row in result["movies"]} for result in results]
            record["comparison"] = {"top_k_overlap": len(sets[0].intersection(sets[1]))}
        write_json(RUNS / f"{record['run_id']}.json", record)
        return record
    except llm_agent.ModelUnavailable as error:
        return graph_failure(Unavailable("MODEL_UNAVAILABLE", str(error)), status_code=503)
    except ValidationError as error:
        return graph_failure(Unavailable("INVALID_PARAMETER", str(error)), status_code=422)
    except Unavailable as error:
        return graph_failure(error)


def run_file(run_id):
    path = RUNS / f"{run_id}.json"
    if not re.fullmatch(r"[0-9a-f]{32}", run_id) or not path.is_file():
        raise HTTPException(404, "任务不存在")
    return path


@app.get("/api/graph/runs/{run_id}")
def run_result(run_id: str):
    return read_json(run_file(run_id))


@app.get("/api/graph/runs/{run_id}/download")
def download(run_id: str):
    return FileResponse(run_file(run_id), filename=f"{run_id}.json", media_type="application/json")


@app.post("/api/graph/runs/{run_id}/ask")
def ask(run_id: str, followup: Followup):
    try:
        tools = tools_ready()
        record = read_json(run_file(run_id))
        if record["graph_version"] != tools.report["graph_version"]:
            raise Unavailable("VERSION_MISMATCH", "该任务使用另一个图谱版本")
        if record["status"] not in {"SUCCESS", "PARTIAL"}:
            raise Unavailable("NOT_COMPLETED", "该任务没有可追问的结果")
        return llm_agent.explain(followup.question, record, followup=True)
    except Unavailable as error:
        return graph_failure(error)
    except llm_agent.ModelUnavailable as error:
        return graph_failure(Unavailable("MODEL_UNAVAILABLE", str(error)), status_code=503)
