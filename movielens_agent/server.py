"""Thin FastAPI application serving the unified MovieLens Agent UI and REST endpoints."""
from __future__ import annotations

from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from movielens_agent import analytics, cleaning, graph_tools, llm, orchestrator
from movielens_agent.config import STATIC_DIR, TASK_NAMES
from movielens_agent.harness import engine as harness_engine
from movielens_agent.provenance import ServiceUnavailable

app = FastAPI(title="MovieLens 智能分析助手")


class AgentQueryRequest(BaseModel):
    question: str | None = Field(None, max_length=1200)
    task: Literal[
        "cleaning", "classification", "clustering", "reduction",
        "recommend", "community", "link",
    ] | None = None
    algorithm: str | None = None
    table: Literal["all", "ratings", "users", "movies"] = "all"
    user_id: int | None = Field(None, gt=0)
    user_ids: list[int] | None = None
    movie_id: int | None = Field(None, gt=0)
    genre: str | None = Field(None, max_length=40)
    community_id: int | None = Field(None, ge=0)
    count: int = Field(10, ge=1, le=50)
    exclude_genres: list[str] = Field(default_factory=list, max_length=18)
    neighbors: int | None = Field(None, ge=5, le=60)
    communities: int | None = Field(None, ge=2, le=30)
    steps: int | None = Field(None, ge=1, le=30)
    damping: float | None = Field(None, ge=0.01, le=0.95)
    n_clusters: int | None = Field(None, ge=2, le=20)
    eps: float | None = Field(None, gt=0, le=20)
    min_samples: int | None = Field(None, ge=2, le=100)
    dimensions: int | None = Field(None, ge=2, le=21)
    threshold: float | None = Field(None, gt=0, le=1)
    clustering_algorithm: Literal["kmeans", "dbscan"] = "kmeans"
    context: dict[str, Any] | None = None


class FollowupRequest(BaseModel):
    question: str = Field(min_length=1, max_length=1200)


class PredictToolRequest(BaseModel):
    user_id: int = Field(gt=0)
    movie_id: int = Field(gt=0)
    algorithm: Literal["logistic_regression", "decision_tree"] = "logistic_regression"


class LlmConfigRequest(BaseModel):
    api_key: str | None = Field(None, max_length=300)
    model: str | None = Field(None, max_length=120)
    endpoint: str | None = Field(None, max_length=300)
    clear_key: bool = False


class HarnessRunRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=4000)
    mode: Literal["standard", "ptc"] = "ptc"
    scope: Literal["pca", "kmeans", "genre_all", "platform"] = "platform"


class HarnessCompareRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=4000)
    scope: Literal["pca", "kmeans", "genre_all", "platform"] = "pca"
    label: str | None = Field(None, max_length=120)
    scenario_id: str | None = Field(None, max_length=60)
    modes: list[Literal["standard", "ptc"]] = Field(default_factory=lambda: ["standard", "ptc"], min_length=1, max_length=2)


def _error_response(error: ServiceUnavailable, default_code: int = 409) -> JSONResponse:
    if error.status == "INVALID_PARAMETER":
        code = 400
    elif error.status == "UNKNOWN_ID":
        code = 404
    else:
        code = default_code
    return JSONResponse({"status": error.status, "reason": str(error)}, status_code=code)


@app.get("/", include_in_schema=False)
def home():
    return FileResponse(STATIC_DIR / "index.html", media_type="text/html")


@app.get("/compare", include_in_schema=False)
def compare_page():
    return FileResponse(STATIC_DIR / "compare.html", media_type="text/html")


@app.get("/assets/{asset:path}", include_in_schema=False)
def static_asset(asset: str):
    base = STATIC_DIR.resolve()
    target = (STATIC_DIR / asset).resolve()
    if not target.is_relative_to(base) or not target.is_file():
        raise HTTPException(404, "静态资源不存在")
    if target.suffix == ".css":
        media = "text/css"
    elif target.suffix == ".js":
        media = "application/javascript"
    else:
        raise HTTPException(404, "不支持的资源类型")
    return FileResponse(target, media_type=media)


@app.get("/api/agent/runs")
def list_agent_runs(limit: int = Query(30, ge=1, le=100)):
    return {"status": "SUCCESS", "runs": orchestrator.list_runs(limit=limit)}


@app.get("/api/viz/graph/overview")
def viz_graph_overview(limit: int = Query(20, ge=8, le=32)):
    try:
        tools = graph_tools.tools_ready()
        return tools.overview_subgraph(limit=limit)
    except ServiceUnavailable as error:
        return _error_response(error)


@app.get("/api/viz/graph/subgraph")
def viz_graph_subgraph(movie_ids: str = Query(""), seed_movie_id: int | None = Query(None, gt=0)):
    try:
        parsed = [int(tok.strip()) for tok in movie_ids.split(",") if tok.strip().isdigit()]
        tools = graph_tools.tools_ready()
        return {"status": "SUCCESS", **tools.movie_subgraph(parsed, seed_movie_id=seed_movie_id)}
    except ServiceUnavailable as error:
        return _error_response(error)


@app.get("/api/viz/analytics/clustering")
def viz_analytics_clustering(
    algorithm: Literal["kmeans", "dbscan"] = "kmeans",
    user_ids: str | None = Query(None),
):
    try:
        parsed = [int(tok.strip()) for tok in (user_ids or "").split(",") if tok.strip().isdigit()] or None
        return analytics.clustering_viz_data(algorithm, user_ids=parsed)
    except ServiceUnavailable as error:
        return _error_response(error)


@app.get("/api/viz/analytics/reduction/{run_id}/{algorithm}")
def viz_analytics_reduction(run_id: str, algorithm: Literal["pca", "truncated_svd"]):
    try:
        record = orchestrator.read_run(run_id)
    except ServiceUnavailable as error:
        return _error_response(error, default_code=404)
    block = next((t for t in record.get("tasks") or [] if t["task"] == "reduction"), None)
    if not block:
        return JSONResponse({"status": "DATA_UNAVAILABLE", "reason": "该记录不包含降维任务"}, status_code=404)
    entry = next((r for r in block.get("results") or [] if r.get("algorithm") == algorithm and r.get("status") == "SUCCESS"), None)
    if not entry:
        return JSONResponse({"status": "DATA_UNAVAILABLE", "reason": "该记录不包含该降维算法的成功结果"}, status_code=404)
    try:
        return analytics.reduction_scatter_data(algorithm, entry.get("artifact_key"), block.get("requested_user_ids"))
    except ServiceUnavailable as error:
        return _error_response(error)


@app.get("/api/system/status")
def system_status():
    return orchestrator.system_status()


@app.get("/api/llm/config")
def get_llm_config():
    return {"status": "SUCCESS", **llm.public_config()}


@app.post("/api/llm/config")
def update_llm_config(body: LlmConfigRequest):
    try:
        cfg = llm.save_config(
            api_key=body.api_key,
            model=body.model,
            endpoint=body.endpoint,
            clear_key=body.clear_key,
        )
        return {"status": "SUCCESS", **cfg}
    except ValueError as error:
        return JSONResponse({"status": "INVALID_PARAMETER", "reason": str(error)}, status_code=400)


@app.post("/api/llm/test")
def test_llm_config(body: LlmConfigRequest):
    try:
        res = llm.test_connection(api_key=body.api_key, model=body.model, endpoint=body.endpoint)
        return {"status": "SUCCESS", **res}
    except ValueError as error:
        return JSONResponse({"status": "INVALID_PARAMETER", "reason": str(error)}, status_code=400)
    except llm.ModelUnavailable as error:
        return JSONResponse({"status": "MODEL_UNAVAILABLE", "reason": str(error)}, status_code=503)


@app.get("/api/cleaning/report")
def cleaning_report():
    state = cleaning.inspect_cleaning()
    if state["status"] != "READY":
        return JSONResponse({"status": state["status"], "reason": state.get("reason")}, status_code=409)
    return state


@app.get("/api/cleaning/samples")
def cleaning_samples(table: Literal["ratings", "users", "movies"] = "ratings", limit: int = Query(8, ge=1, le=30)):
    try:
        return {"status": "SUCCESS", "table": table, "rows": cleaning.read_cleaned_samples(table, limit=limit)}
    except ServiceUnavailable as error:
        return _error_response(error)


@app.get("/api/cleaning/report/download")
def cleaning_report_download(format: Literal["html", "json"] = "html"):
    state = cleaning.inspect_cleaning()
    if state["status"] != "READY":
        return JSONResponse({"status": state["status"], "reason": state.get("reason")}, status_code=409)
    if format == "json":
        return JSONResponse(state, headers={"Content-Disposition": 'attachment; filename="movielens-cleaning-report.json"'})
    record = {
        "run_id": state["source_run_id"],
        "question": "MovieLens 1M 数据清洗与五维质量评估报告",
        "mode": "structured",
        "status": "SUCCESS",
        "versions": {
            "data_version": state["data_version"],
            "rule_version": state["rule_version"],
            "metric_version": state["metric_version"],
        },
        "answer": orchestrator.deterministic_summary([{"task": "cleaning", "title": TASK_NAMES["cleaning"], "status": "SUCCESS", "cleaning": state}]),
        "tasks": [{
            "task": "cleaning",
            "title": TASK_NAMES["cleaning"],
            "results": [{
                "algorithm": "hadoop_clean",
                "status": "SUCCESS",
                "dataset_composite": state["dataset_composite"],
                "job_count": state["job_count"],
            }],
            "limitations": state["limitations"],
        }],
    }
    return HTMLResponse(
        orchestrator.render_html_report(record),
        headers={"Content-Disposition": 'attachment; filename="movielens-cleaning-report.html"'},
    )


@app.post("/api/agent/runs")
def create_agent_run(body: AgentQueryRequest):
    try:
        overrides = body.model_dump(exclude_unset=True, exclude={"question", "task", "algorithm", "context"})
        return orchestrator.execute_run(body.model_dump(exclude_none=True), explicit_overrides=overrides)
    except llm.ModelUnavailable as error:
        return JSONResponse({"status": "MODEL_UNAVAILABLE", "reason": str(error)}, status_code=503)
    except ServiceUnavailable as error:
        return _error_response(error)


@app.get("/api/agent/runs/{run_id}")
def get_agent_run(run_id: str):
    try:
        return orchestrator.read_run(run_id)
    except ServiceUnavailable as error:
        return _error_response(error)


@app.get("/api/agent/runs/{run_id}/download")
def download_agent_run(run_id: str, format: Literal["html", "json"] = "html"):
    try:
        record = orchestrator.read_run(run_id)
    except ServiceUnavailable as error:
        return _error_response(error)
    if format == "json":
        return JSONResponse(record, headers={"Content-Disposition": f'attachment; filename="movielens-run-{run_id[:8]}.json"'})
    return HTMLResponse(
        orchestrator.render_html_report(record),
        headers={"Content-Disposition": f'attachment; filename="movielens-report-{run_id[:8]}.html"'},
    )


@app.get("/api/agent/runs/{run_id}/plot/{algorithm}.svg")
def agent_reduction_plot(run_id: str, algorithm: Literal["pca", "truncated_svd"]):
    try:
        record = orchestrator.read_run(run_id)
    except ServiceUnavailable as error:
        raise HTTPException(404, str(error)) from None
    block = next((t for t in record.get("tasks") or [] if t["task"] == "reduction"), None)
    if not block:
        raise HTTPException(404, "该记录不包含降维任务")
    entry = next((r for r in block.get("results") or [] if r.get("algorithm") == algorithm and r.get("status") == "SUCCESS"), None)
    if not entry:
        raise HTTPException(404, "该记录不包含该降维算法的成功结果")
    try:
        svg = analytics.render_reduction_svg(algorithm, entry.get("artifact_key"), block.get("requested_user_ids"))
    except ServiceUnavailable as error:
        raise HTTPException(409, str(error)) from None
    return Response(svg, media_type="image/svg+xml")


@app.post("/api/agent/runs/{run_id}/ask")
def ask_agent_run(run_id: str, body: FollowupRequest):
    try:
        return orchestrator.followup_run(run_id, body.question)
    except llm.ModelUnavailable as error:
        return JSONResponse({"status": "MODEL_UNAVAILABLE", "reason": str(error)}, status_code=503)
    except ServiceUnavailable as error:
        return _error_response(error)


@app.get("/api/agent/entity/{kind}/{identifier}")
def entity_detail(kind: Literal["user", "movie", "genre"], identifier: str):
    try:
        return orchestrator.inspect_entity(kind, identifier)
    except ServiceUnavailable as error:
        return _error_response(error)


@app.post("/api/tools/predict")
def direct_predict(body: PredictToolRequest):
    try:
        return analytics.predict(body.user_id, body.movie_id, body.algorithm)
    except ServiceUnavailable as error:
        return _error_response(error)


@app.get("/api/tools/cluster/{user_id}")
def direct_cluster(
    user_id: int,
    algorithm: Literal["kmeans", "dbscan"] = "kmeans",
    n_clusters: int | None = None,
    eps: float | None = None,
    min_samples: int | None = None,
):
    try:
        return analytics.cluster(user_id, algorithm, n_clusters=n_clusters, eps=eps, min_samples=min_samples)
    except ServiceUnavailable as error:
        return _error_response(error)


@app.get("/api/tools/graph/evaluation")
def direct_graph_evaluation():
    try:
        tools = graph_tools.tools_ready()
        report = graph_tools.active_evaluation(tools)
        if report is None:
            raise ServiceUnavailable("NOT_COMPLETED", "当前图谱版本的离线评价报告尚未生成")
        return report
    except ServiceUnavailable as error:
        return _error_response(error)


@app.get("/api/harness/presets")
def harness_presets():
    return {
        "status": "SUCCESS",
        "presets": harness_engine.PRESET_SCENARIOS,
        "llm": llm.public_config(),
    }


@app.post("/api/harness/run")
def harness_run(body: HarnessRunRequest):
    try:
        record = harness_engine.run_agent_mode(
            body.prompt,
            mode=body.mode,
            scope=body.scope,
        )
        return {"status": "SUCCESS", **record}
    except ValueError as error:
        return JSONResponse({"status": "INVALID_PARAMETER", "reason": str(error)}, status_code=400)
    except llm.ModelUnavailable as error:
        return JSONResponse({"status": "MODEL_UNAVAILABLE", "reason": str(error)}, status_code=503)
    except ServiceUnavailable as error:
        return _error_response(error)


@app.post("/api/harness/compare")
def harness_compare(body: HarnessCompareRequest):
    try:
        modes = tuple(dict.fromkeys(body.modes))
        record = harness_engine.run_comparison(
            body.prompt,
            scope=body.scope,
            label=body.label,
            scenario_id=body.scenario_id,
            modes=modes,  # type: ignore[arg-type]
        )
        return {"status": "SUCCESS", **record}
    except ValueError as error:
        return JSONResponse({"status": "INVALID_PARAMETER", "reason": str(error)}, status_code=400)
    except llm.ModelUnavailable as error:
        return JSONResponse({"status": "MODEL_UNAVAILABLE", "reason": str(error)}, status_code=503)
    except ServiceUnavailable as error:
        return _error_response(error)


@app.get("/api/harness/comparisons")
def harness_list_comparisons(limit: int = Query(40, ge=1, le=100)):
    return {"status": "SUCCESS", "comparisons": harness_engine.list_comparisons(limit=limit)}


@app.get("/api/harness/comparisons/{comparison_id}")
def harness_get_comparison(comparison_id: str):
    try:
        return {"status": "SUCCESS", **harness_engine.read_comparison(comparison_id)}
    except FileNotFoundError as error:
        return JSONResponse({"status": "UNKNOWN_ID", "reason": str(error)}, status_code=404)
