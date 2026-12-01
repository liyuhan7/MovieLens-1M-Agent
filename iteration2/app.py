"""Small local Agent API. Every answer is computed from registered artifacts."""
import json
import hashlib
from html import escape
import re
import time
import uuid
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse, Response
from pydantic import BaseModel
from sklearn.cluster import DBSCAN, KMeans
from sklearn.decomposition import PCA, TruncatedSVD
from sklearn.metrics import adjusted_rand_score, normalized_mutual_info_score
from starlette.routing import NoMatchFound

from train import GENRES, HERE, OUTPUT, SOURCE, cluster_metrics, event_features, rounded
import llm_agent

app = FastAPI(title="MovieLens 1M 迭代二分析 Agent")
RUNS = OUTPUT / "runs"
_cache = None
GENRE_ZH = {"Action": "动作", "Adventure": "冒险", "Animation": "动画", "Children's": "儿童",
            "Comedy": "喜剧", "Crime": "犯罪", "Documentary": "纪录", "Drama": "剧情",
            "Fantasy": "奇幻", "Film-Noir": "黑色电影", "Horror": "恐怖", "Musical": "歌舞",
            "Mystery": "悬疑", "Romance": "爱情", "Sci-Fi": "科幻", "Thriller": "惊悚",
            "War": "战争", "Western": "西部"}


def cluster_title(result):
    if result.get("is_noise") or result.get("cluster_id") == -1:
        return "离群用户（未归入稳定群体）"
    genres = result.get("top_genres") or []
    return " · ".join(GENRE_ZH.get(name, name) for name in genres[:3]) + "偏好群" if genres else "已识别偏好群"


def coordinate_group_summaries(data, labels):
    """Describe the exact clusters used to color a reduction result."""
    profiles = data["profiles"][data["eligible"]]
    ranked = {}
    for group in sorted(set(int(value) for value in labels) - {-1}):
        preferences = profiles[labels == group, :len(GENRES)].mean(axis=0)
        ranked[str(group)] = [GENRES[int(index)] for index in np.argsort(preferences)[::-1]]
    lengths = {group: 3 for group in ranked}
    while True:
        names = {group: tuple(genres[:lengths[group]]) for group, genres in ranked.items()}
        duplicates = {group for group, name in names.items() if list(names.values()).count(name) > 1}
        if not duplicates or all(lengths[group] == len(GENRES) for group in duplicates):
            break
        for group in duplicates:
            lengths[group] = min(lengths[group] + 1, len(GENRES))
    return {group: {"top_genres": genres[:lengths[group]],
                    "display_name": " · ".join(GENRE_ZH.get(name, name) for name in genres[:lengths[group]]) + "偏好群",
                    "user_count": int(np.sum(labels == int(group)))}
            for group, genres in ranked.items()}


class PredictionRequest(BaseModel):
    user_id: int
    movie_id: int
    algorithm: str = "logistic_regression"


class RunRequest(BaseModel):
    task_type: str
    question: str


class QuestionRequest(BaseModel):
    message: str


def artifacts():
    global _cache
    if _cache is None:
        path = OUTPUT / "report.json"
        model_path = OUTPUT / "models.joblib"
        if not path.is_file() or not model_path.is_file():
            raise HTTPException(503, "未完成：缺少本次清洗数据训练的模型或评价报告")
        report = json.loads(path.read_text(encoding="utf-8"))
        source_report_path = SOURCE / "iteration1-report.json"
        if not source_report_path.is_file():
            raise HTTPException(503, "数据不可用：缺少 Hadoop 清洗报告")
        source_report = json.loads(source_report_path.read_text(encoding="utf-8"))
        if (source_report.get("run_id") != report.get("source_run_id") or
                source_report.get("output_data_version") != report.get("input_data_version")):
            raise HTTPException(503, "数据版本不一致：清洗报告与模型报告不匹配")
        for name in ("ratings", "users", "movies"):
            source_file = SOURCE / f"{name}.dat"
            if not source_file.is_file():
                raise HTTPException(503, f"数据不可用：缺少 Hadoop 清洗文件 {name}.dat")
            expected = source_report.get("cleaned_sha256", {}).get(name)
            if not expected or hashlib.sha256(source_file.read_bytes()).hexdigest() != expected:
                raise HTTPException(503, f"数据版本不一致：{name}.dat 与清洗报告不匹配")
        _cache = (report, joblib.load(model_path))
    return _cache


def metadata(report):
    return {"model_version": report["model_version"],
            "input_data_version": report["input_data_version"],
            "source_run_id": report["source_run_id"],
            "rule_version": report["rule_version"],
            "metric_version": report["metric_version"],
            "split": report["split"], "split_version": "T1-2002-01-01_T2-2002-07-01"}


def predict(user_id, movie_id, algorithm):
    report, data = artifacts()
    if algorithm not in report["classification"]:
        return {"status": "INVALID_PARAMETER", "reason": "未实现的分类算法"}
    users, movies = data["users"], data["movies"]
    if user_id not in set(users.user_id):
        return {"status": "UNKNOWN_USER", "reason": f"UserID {user_id} 不存在"}
    if movie_id not in set(movies.movie_id):
        return {"status": "UNKNOWN_MOVIE", "reason": f"MovieID {movie_id} 不存在"}
    row = pd.DataFrame({"user_id": [user_id], "movie_id": [movie_id],
                        "rating": [0], "timestamp": [0]})
    features = event_features(row, users, movies, data["stats"])
    saved = data["classification"][algorithm]
    probability = float(saved["model"].predict_proba(saved["scaler"].transform(features))[:, 1][0])
    config = report["classification"][algorithm]
    return {"status": "SUCCESS", "algorithm": algorithm, "user_id": user_id,
            "movie_id": movie_id, "result": {"predicted_class": int(probability >= .5),
                                             "positive_probability": round(probability, 5)},
            "parameters": config["parameters"], "metrics": config["test_metrics"],
            "validation_metrics": config["validation_metrics"],
            "limitations": "仅预测在发生评分时是否给出至少 4 分；用户与电影历史冻结在 T1。",
            **metadata(report)}


def cluster(user_id, algorithm, n_clusters=None, eps=None, min_samples=None):
    report, data = artifacts()
    if algorithm not in report["clustering"]:
        return {"status": "INVALID_PARAMETER", "reason": "未实现的聚类算法"}
    ids = data["profile_ids"]
    position = np.flatnonzero(ids == user_id)
    if not len(position):
        return {"status": "UNKNOWN_USER", "reason": f"UserID {user_id} 不存在"}
    pos = int(position[0])
    if not bool(data["eligible"][pos]):
        return {"status": "INSUFFICIENT_HISTORY",
                "reason": f"用户 {user_id} 在 T1 前只有 {int(data['counts'][pos])} 条评分，低于 20 条门槛"}
    fit_pos = int(np.flatnonzero(data["cluster"]["ids"] == user_id)[0])
    custom = n_clusters is not None or eps is not None or min_samples is not None
    if algorithm == "kmeans" and (eps is not None or min_samples is not None):
        return {"status": "INVALID_PARAMETER", "reason": "K-Means 只接受 n_clusters"}
    if algorithm == "dbscan" and n_clusters is not None:
        return {"status": "INVALID_PARAMETER", "reason": "DBSCAN 不接受 n_clusters"}
    if n_clusters is not None and not 2 <= n_clusters <= 20:
        return {"status": "INVALID_PARAMETER", "reason": "n_clusters 须为 2–20"}
    if eps is not None and not 0 < eps <= 20:
        return {"status": "INVALID_PARAMETER", "reason": "eps 须在 0–20 之间"}
    if min_samples is not None and not 2 <= min_samples <= 100:
        return {"status": "INVALID_PARAMETER", "reason": "min_samples 须为 2–100"}
    config = report["clustering"][algorithm]
    if custom:
        params = {"n_clusters": n_clusters or config["parameters"].get("n_clusters")} if algorithm == "kmeans" else {
            "eps": eps if eps is not None else config["parameters"]["eps"],
            "min_samples": min_samples if min_samples is not None else config["parameters"]["min_samples"]}
        key = hashlib.sha256((report["model_version"] + algorithm + json.dumps(params, sort_keys=True) +
                              hashlib.sha256(Path(__file__).read_bytes()).hexdigest()).encode()).hexdigest()[:12]
        directory = OUTPUT / "clusterings"
        directory.mkdir(exist_ok=True)
        cache_file = directory / f"{key}.npz"
        metric_file = directory / f"{key}.json"
        if cache_file.is_file() and metric_file.is_file():
            labels = np.load(cache_file)["labels"]
            metrics = json.loads(metric_file.read_text(encoding="utf-8"))
        else:
            x = data["cluster"]["x"]
            fitted = (KMeans(n_clusters=params["n_clusters"], n_init=10, random_state=42)
                      if algorithm == "kmeans" else DBSCAN(**params)).fit(x)
            labels = fitted.labels_.astype(np.int16)
            metrics = cluster_metrics(data["cluster"]["x"], labels)
            np.savez_compressed(cache_file, labels=labels)
            metric_file.write_text(json.dumps(metrics, ensure_ascii=False), encoding="utf-8")
        model_version = report["model_version"] + "-" + key
    else:
        labels = data["cluster"]["labels"][algorithm]
        params, metrics, model_version = config["parameters"], config["metrics"], report["model_version"]
    label = int(labels[fit_pos])
    summary = config["summaries"].get(str(label)) if label >= 0 else None
    if custom and label >= 0:
        mask = labels == label
        values = data["profiles"][data["eligible"]][mask]
        top = [GENRES[int(j)] for j in np.argsort(values[:, :len(GENRES)].mean(axis=0))[-3:][::-1]]
        summary = {"top_genres": top, "summary": f"偏好类型：{'、'.join(top)}；群体人数 {int(mask.sum())}"}
    profile_values = data["profiles"][pos]
    top_profile = np.argsort(profile_values[:len(GENRES)])[-3:][::-1]
    return {"status": "SUCCESS", "algorithm": algorithm, "user_id": user_id,
            "result": {"cluster_id": label, "is_noise": label == -1,
                       "summary": summary["summary"] if summary else "DBSCAN 噪声点，无群体摘要",
                       "top_genres": summary["top_genres"] if summary else [],
                       "profile": {"training_rating_count": int(data["counts"][pos]),
                                   "top_genres": [GENRES[int(j)] for j in top_profile]}},
            "parameters": params, "metrics": metrics,
            "limitations": "群体是训练期偏好的无监督划分，没有真实群体标签。",
            **metadata(report), "model_version": model_version}


def dynamic_reduction(algorithm, dimensions, threshold, report, data,
                      clustering_algorithm="kmeans", n_clusters=None, eps=None, min_samples=None):
    cluster_data = data["cluster"]
    scaler = cluster_data["scaler"]
    x = (cluster_data["x"] + scaler.mean_ / scaler.scale_).astype(np.float32)
    maximum = x.shape[1]
    if dimensions is not None and not 2 <= dimensions <= maximum:
        return {"status": "INVALID_PARAMETER", "reason": f"目标维数须在 2–{maximum} 之间"}
    if threshold is not None and not 0 < threshold <= 1:
        return {"status": "INVALID_PARAMETER", "reason": "信息保留阈值须在 0–1 之间"}
    if dimensions is not None and threshold is not None:
        return {"status": "INVALID_PARAMETER", "reason": "目标维数和信息阈值请只指定一项"}
    if clustering_algorithm not in ("kmeans", "dbscan"):
        return {"status": "INVALID_PARAMETER", "reason": "对照聚类算法须为 kmeans 或 dbscan"}
    if clustering_algorithm == "kmeans" and (eps is not None or min_samples is not None):
        return {"status": "INVALID_PARAMETER", "reason": "K-Means 对照只接受 n_clusters"}
    if clustering_algorithm == "dbscan" and n_clusters is not None:
        return {"status": "INVALID_PARAMETER", "reason": "DBSCAN 对照不接受 n_clusters"}
    if n_clusters is not None and not 2 <= n_clusters <= 20:
        return {"status": "INVALID_PARAMETER", "reason": "n_clusters 须为 2–20"}
    if eps is not None and not 0 < eps <= 20:
        return {"status": "INVALID_PARAMETER", "reason": "eps 须在 0–20 之间"}
    if min_samples is not None and not 2 <= min_samples <= 100:
        return {"status": "INVALID_PARAMETER", "reason": "min_samples 须为 2–100"}
    base = report["clustering"][clustering_algorithm]["parameters"]
    compare_params = ({"n_clusters": n_clusters or base["n_clusters"]} if clustering_algorithm == "kmeans"
                      else {"eps": eps if eps is not None else base["eps"],
                            "min_samples": min_samples if min_samples is not None else base["min_samples"]})
    params = {"dimensions": dimensions, "threshold": threshold,
              "clustering_algorithm": clustering_algorithm, "clustering_parameters": compare_params}
    key = hashlib.sha256((report["model_version"] + algorithm + json.dumps(params, sort_keys=True) +
                          hashlib.sha256(Path(__file__).read_bytes()).hexdigest()).encode()).hexdigest()[:12]
    directory = OUTPUT / "reductions"
    directory.mkdir(exist_ok=True)
    json_path, coords_path, model_path = (directory / f"{key}.{suffix}" for suffix in ("json", "npz", "joblib"))
    if json_path.is_file() and coords_path.is_file() and model_path.is_file():
        return json.loads(json_path.read_text(encoding="utf-8"))
    constructor = PCA if algorithm == "pca" else TruncatedSVD
    if threshold is not None:
        trial = constructor(n_components=maximum, random_state=42).fit(x)
        accumulated = np.cumsum(trial.explained_variance_ratio_)
        if accumulated[-1] + 1e-8 < threshold:
            return {"status": "INVALID_PARAMETER", "reason": f"该算法最高信息保留率为 {float(accumulated[-1]):.5f}"}
        dimensions = max(2, int(np.searchsorted(accumulated, threshold) + 1))
    dimensions = dimensions or 2
    started = time.perf_counter()
    model = constructor(n_components=dimensions, random_state=42)
    coords = model.fit_transform(x).astype(np.float32)
    fit_seconds = rounded(time.perf_counter() - started)
    reconstructed = model.inverse_transform(coords)
    default_compare = all(compare_params[name] == base[name] for name in compare_params)
    original = (cluster_data["labels"][clustering_algorithm] if default_compare else
                (KMeans(n_clusters=compare_params["n_clusters"], n_init=10, random_state=42)
                 if clustering_algorithm == "kmeans" else DBSCAN(**compare_params)).fit(cluster_data["x"]).labels_)
    fitted = (KMeans(n_clusters=compare_params["n_clusters"], n_init=10, random_state=42)
              if clustering_algorithm == "kmeans" else DBSCAN(**compare_params)).fit(coords)
    comparison = {"before": cluster_metrics(x, original),
                  "after": cluster_metrics(coords, fitted.labels_),
                  "ari": rounded(adjusted_rand_score(original, fitted.labels_)),
                  "nmi": rounded(normalized_mutual_info_score(original, fitted.labels_))}
    joblib.dump(model, model_path)
    np.savez_compressed(coords_path, coordinates=coords, labels=original)
    result = {"status": "SUCCESS", "artifact_key": key,
              "model_version": report["model_version"] + "-" + key,
              "original_dimensions": int(x.shape[1]), "reduced_dimensions": dimensions,
              "explained_variance": rounded(np.sum(model.explained_variance_ratio_)),
              "reconstruction_rmse": rounded(np.sqrt(np.mean((x - reconstructed) ** 2))),
              "clustering_comparison": comparison,
              "comparison_algorithm": clustering_algorithm, "comparison_parameters": compare_params,
              "parameters": {"n_components": dimensions, "information_threshold": threshold},
              "resource_usage": {"fit_seconds": fit_seconds, "input_bytes": int(x.nbytes),
                                 "coordinate_bytes": int(coords.nbytes), "model_bytes": model_path.stat().st_size}}
    json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def reduction(algorithm, user_ids=None, dimensions=None, threshold=None,
              clustering_algorithm="kmeans", n_clusters=None, eps=None, min_samples=None):
    report, data = artifacts()
    if algorithm not in report["reduction"]:
        return {"status": "INVALID_PARAMETER", "reason": "未实现的降维算法"}
    ids = data["cluster"]["ids"]
    if user_ids is not None:
        unknown = sorted(set(user_ids) - set(ids))
        if unknown:
            return {"status": "INSUFFICIENT_HISTORY", "reason": f"用户 {unknown} 不存在或训练期历史不足"}
    custom_compare = (clustering_algorithm != "kmeans" or n_clusters is not None or
                      eps is not None or min_samples is not None)
    if dimensions is not None or threshold is not None or custom_compare:
        config = dynamic_reduction(algorithm, dimensions, threshold, report, data,
                                   clustering_algorithm, n_clusters, eps, min_samples)
        if config["status"] != "SUCCESS":
            return config
    else:
        config = report["reduction"][algorithm]
    return {"status": "SUCCESS", "algorithm": algorithm,
            "artifact_key": config.get("artifact_key"),
            "result": {"user_count": int(len(user_ids) if user_ids is not None else len(ids)),
                       "original_dimensions": config["original_dimensions"],
                       "reduced_dimensions": config["reduced_dimensions"],
                       "explained_variance": config["explained_variance"],
                       "reconstruction_rmse": config["reconstruction_rmse"],
                       "clustering_comparison": config["clustering_comparison"],
                       "comparison_algorithm": config.get("comparison_algorithm", "kmeans"),
                       "comparison_parameters": config.get("comparison_parameters", report["clustering"]["kmeans"]["parameters"])},
            "parameters": config["parameters"], "resource_usage": config["resource_usage"],
            "limitations": "图中展示前两个坐标维度；ARI/NMI 是与原始聚类的一致性。",
            **metadata(report), "model_version": config.get("model_version", report["model_version"])}


def logistic_regression_tool(user_id, movie_id):
    return predict(user_id, movie_id, "logistic_regression")


def decision_tree_tool(user_id, movie_id):
    return predict(user_id, movie_id, "decision_tree")


def kmeans_tool(user_id, *, n_clusters=None):
    return cluster(user_id, "kmeans", n_clusters=n_clusters)


def dbscan_tool(user_id, *, eps=None, min_samples=None):
    return cluster(user_id, "dbscan", eps=eps, min_samples=min_samples)


def pca_tool(user_ids=None, dimensions=None, threshold=None, **comparison):
    return reduction("pca", user_ids, dimensions, threshold, **comparison)


def truncated_svd_tool(user_ids=None, dimensions=None, threshold=None, **comparison):
    return reduction("truncated_svd", user_ids, dimensions, threshold, **comparison)


TOOLS = {
    "classification": {"logistic_regression": logistic_regression_tool,
                       "decision_tree": decision_tree_tool},
    "clustering": {"kmeans": kmeans_tool, "dbscan": dbscan_tool},
    "reduction": {"pca": pca_tool, "truncated_svd": truncated_svd_tool},
}


def select_algorithms(question, task_type):
    q = question.lower()
    if task_type == "classification":
        if "逻辑回归" in q and "决策树" not in q:
            return ["logistic_regression"]
        if "决策树" in q and "逻辑回归" not in q:
            return ["decision_tree"]
        return ["logistic_regression", "decision_tree"]
    if task_type == "clustering":
        if "dbscan" in q and "k-means" not in q and "kmeans" not in q:
            return ["dbscan"]
        if ("k-means" in q or "kmeans" in q) and "dbscan" not in q:
            return ["kmeans"]
        return ["kmeans", "dbscan"]
    if "pca" in q and "svd" not in q:
        return ["pca"]
    if "svd" in q and "pca" not in q:
        return ["truncated_svd"]
    return ["pca", "truncated_svd"]


def user_set_from_question(question):
    marked = re.findall(r"(?:用户|user\s*id)\s*[:：#]?\s*(\d+)", question, re.I)
    listed = re.search(r"(?:用户|users?)\s*[:：#]?\s*(\d+(?:\s*[,，、和及与]\s*\d+)+)", question, re.I)
    values = [int(x) for x in marked]
    if listed:
        values.extend(int(x) for x in re.findall(r"\d+", listed.group(1)))
    return list(dict.fromkeys(values)) or None


def execute_model(task_type, question):
    if task_type not in TOOLS:
        return {"status": "INVALID_PARAMETER", "reason": "任务类型须为 classification、clustering 或 reduction"}
    planned = llm_agent.plan(task_type, question)
    allowed = {name + "_tool": name for name in TOOLS[task_type]}
    by_algorithm = {}
    for call in planned["calls"]:
        name, args = call["name"], call["arguments"]
        if name not in allowed or not isinstance(args, dict):
            return {"status": "INVALID_PARAMETER", "reason": "大模型选择了无效工具或参数"}
        by_algorithm[allowed[name]] = args
    if not by_algorithm:
        return {"status": "INVALID_PARAMETER", "reason": planned["reason"]}
    expected = select_algorithms(question, task_type)
    template = next(iter(by_algorithm.values()))
    results = []
    user_ids = None
    for algorithm in expected:
        args = by_algorithm.get(algorithm, template)
        try:
            if task_type == "classification":
                user, movie = args["user_id"], args["movie_id"]
                explicit_user = re.search(r"(?:user\s*id|用户)\s*[:：#]?\s*(\d+)", question, re.I)
                explicit_movie = re.search(r"(?:movie\s*id|电影)\s*[:：#]?\s*(\d+)", question, re.I)
                if explicit_user:
                    user = int(explicit_user.group(1))
                if explicit_movie:
                    movie = int(explicit_movie.group(1))
                if type(user) is not int or type(movie) is not int or user <= 0 or movie <= 0:
                    raise ValueError("用户或电影 ID 无效")
                results.append(TOOLS[task_type][algorithm](user, movie))
            elif task_type == "clustering":
                users = args["user_ids"]
                if (not isinstance(users, list) or not 1 <= len(users) <= 100 or
                    any(type(uid) is not int or uid <= 0 for uid in users)):
                    raise ValueError("需要 1–100 个有效 UserID")
                explicit = user_set_from_question(question)
                if explicit:
                    users = explicit
                n = args.get("n_clusters")
                eps, minimum = args.get("eps"), args.get("min_samples")
                if (n is not None and type(n) is not int or
                    eps is not None and type(eps) not in (int, float) or
                    minimum is not None and type(minimum) is not int):
                    raise ValueError("聚类参数类型无效")
                for uid in users:
                    results.append(TOOLS[task_type][algorithm](uid, **({"n_clusters": n} if algorithm == "kmeans" else
                                                                      {"eps": eps, "min_samples": minimum})))
            else:
                users = args.get("user_ids")
                if users is not None and (not isinstance(users, list) or not 1 <= len(users) <= 100 or
                                          any(type(uid) is not int or uid <= 0 for uid in users)):
                    raise ValueError("UserID 列表无效")
                explicit = user_set_from_question(question)
                if explicit:
                    users = explicit
                dimensions, threshold = args.get("dimensions"), args.get("threshold")
                compare = args.get("clustering_algorithm", "kmeans")
                n, eps, minimum = args.get("n_clusters"), args.get("eps"), args.get("min_samples")
                if (dimensions is not None and type(dimensions) is not int or
                    threshold is not None and type(threshold) not in (int, float) or
                    n is not None and type(n) is not int or
                    eps is not None and type(eps) not in (int, float) or
                    minimum is not None and type(minimum) is not int):
                    raise ValueError("降维或聚类参数类型无效")
                user_ids = users
                results.append(TOOLS[task_type][algorithm](users, dimensions, threshold,
                               clustering_algorithm=compare, n_clusters=n, eps=eps, min_samples=minimum))
        except (KeyError, TypeError, ValueError) as error:
            return {"status": "INVALID_PARAMETER", "reason": str(error)}
    result = {"status": "SUCCESS", "task_type": task_type, "results": results,
              "agent_provider": "DeepSeek", "agent_model": planned["model"],
              "agent_request_id": planned["request_id"], "tool_calls": list(by_algorithm)}
    if task_type == "reduction":
        result["requested_user_ids"] = user_ids
    return result


def run_path(run_id):
    if not re.fullmatch(r"[a-f0-9]{32}", run_id):
        raise HTTPException(404, "分析任务不存在")
    path = RUNS / f"{run_id}.json"
    if not path.is_file():
        raise HTTPException(404, "分析任务不存在")
    return path


def read_run(run_id):
    record = json.loads(run_path(run_id).read_text(encoding="utf-8"))
    current = json.loads((OUTPUT / "report.json").read_text(encoding="utf-8"))
    if record["model_version"] != current["model_version"]:
        record["status"] = "VERSION_MISMATCH"
        record["reason"] = "任务使用的模型版本与当前模型版本不一致，请重新提交查询"
    return record


def workspace_page(path: Path, active_page: str):
    links = [("home", app.url_path_for("home"), "用户分析")]
    try:
        graph_path = app.url_path_for("graph_home")
    except NoMatchFound:
        pass
    else:
        links.append(("graph_home", graph_path, "知识图谱"))

    tabs = "".join(
        f'<a href="{url}"' + (' aria-current="page"' if name == active_page else "") + f'>{label}</a>'
        for name, url, label in links
    )
    navigation = (
        '<header class="workspace-navbar">'
        f'<a class="workspace-navbar__brand" href="{links[0][1]}">'
        '<span class="workspace-navbar__mark" aria-hidden="true">ML</span>MovieLens Agent</a>'
        f'<nav class="workspace-navbar__links" aria-label="工作台切换">{tabs}</nav></header>'
    )
    html = path.read_text(encoding="utf-8").replace("<!-- workspace-navigation -->", navigation, 1)
    return HTMLResponse(html)


@app.get("/workspace.css", include_in_schema=False)
def workspace_style():
    return FileResponse(HERE / "workspace.css", media_type="text/css")


@app.get("/", name="home")
def home():
    return workspace_page(HERE / "index.html", "home")


@app.post("/api/analysis/predictions")
def prediction_endpoint(body: PredictionRequest):
    return predict(body.user_id, body.movie_id, body.algorithm)


@app.get("/api/analysis/clusters/{user_id}")
def cluster_endpoint(user_id: int, algorithm: str = "kmeans", n_clusters: int | None = None,
                     eps: float | None = None, min_samples: int | None = None):
    return cluster(user_id, algorithm, n_clusters, eps, min_samples)


@app.get("/api/analysis/profiles/{user_id}")
def profile_endpoint(user_id: int):
    report, data = artifacts()
    match = np.flatnonzero(data["profile_ids"] == user_id)
    if not len(match):
        return {"status": "UNKNOWN_USER", "reason": f"UserID {user_id} 不存在"}
    position = int(match[0])
    if not bool(data["eligible"][position]):
        return {"status": "INSUFFICIENT_HISTORY", "reason": "训练期评分少于 20 条"}
    values = data["profiles"][position]
    return {"status": "SUCCESS", "user_id": user_id,
            "training_rating_count": int(data["counts"][position]),
            "genre_preference": {genre: round(float(value), 5)
                                 for genre, value in zip(GENRES, values[:len(GENRES)])},
            "profile_dimensions": int(len(values)), **metadata(report)}


@app.get("/api/analysis/reductions/{algorithm}/coordinates")
def coordinates_endpoint(algorithm: str, analysis_run_id: str,
                         user_ids: str | None = Query(None)):
    run = read_run(analysis_run_id)
    if run["status"] != "SUCCESS":
        raise HTTPException(409, run.get("reason") or "任务未完成")
    report, data = artifacts()
    if run["task_type"] != "reduction":
        raise HTTPException(400, "该任务不是降维任务")
    entry = next((item for item in run["result"]["results"] if item["algorithm"] == algorithm), None)
    if entry is None:
        raise HTTPException(400, "该任务未调用此降维算法")
    ids = data["cluster"]["ids"]
    saved = np.load(OUTPUT / "reductions" / f"{entry['artifact_key']}.npz") if entry.get("artifact_key") else None
    xy = saved["coordinates"] if saved is not None else data["coordinates"][algorithm]
    labels = saved["labels"] if saved is not None else data["cluster"]["labels"]["kmeans"]
    requested = (set(int(x) for x in user_ids.split(",")) if user_ids else
                 set(run["result"]["requested_user_ids"]) if run["result"].get("requested_user_ids") else None)
    if requested is not None and not requested.issubset(set(ids)):
        raise HTTPException(400, "用户不存在或训练期历史不足，无法提供降维坐标")
    rows = [{"user_id": int(uid), "x": round(float(point[0]), 5),
             "y": round(float(point[1]), 5),
             "cluster_id": int(labels[i])}
            for i, (uid, point) in enumerate(zip(ids, xy))
            if requested is None or int(uid) in requested]
    return {"status": "SUCCESS", "coordinates": rows,
            "group_summaries": coordinate_group_summaries(data, labels),
            "model_version": report["model_version"]}


@app.get("/api/analysis/reductions/{algorithm}/plot.svg")
def plot_endpoint(algorithm: str, analysis_run_id: str):
    run = read_run(analysis_run_id)
    if run["status"] != "SUCCESS":
        raise HTTPException(409, run.get("reason") or "任务未完成")
    _, data = artifacts()
    if run["task_type"] != "reduction":
        raise HTTPException(400, "该任务不是降维任务")
    entry = next((item for item in run["result"]["results"] if item["algorithm"] == algorithm), None)
    if entry is None:
        raise HTTPException(400, "该任务未调用此降维算法")
    saved = np.load(OUTPUT / "reductions" / f"{entry['artifact_key']}.npz") if entry.get("artifact_key") else None
    xy = saved["coordinates"] if saved is not None else data["coordinates"][algorithm]
    labels = saved["labels"] if saved is not None else data["cluster"]["labels"]["kmeans"]
    requested = run["result"].get("requested_user_ids")
    if requested:
        mask = np.isin(data["cluster"]["ids"], requested)
        xy, labels = xy[mask], labels[mask]
    chosen = np.linspace(0, len(xy) - 1, min(len(xy), 2500), dtype=int)
    sample = xy[chosen]
    low, high = sample.min(axis=0), sample.max(axis=0)
    scaled = (sample - low) / np.maximum(high - low, 1e-6)
    colors = ("#3B64E7", "#008C7A", "#B86C1B", "#8749A0", "#687A1A",
              "#0B83A4", "#B94F62", "#8E613D", "#5A54B8", "#2C8B49")
    def color_for(label):
        label = int(label)
        return "#64748B" if label == -1 else colors[label] if label < len(colors) else f"hsl({round(label * 137.508) % 360} 62% 43%)"
    circles = "".join(f'<circle cx="{25 + p[0] * 650:.1f}" cy="{280 - p[1] * 250:.1f}" r="2.5" fill="{color_for(labels[i])}" fill-opacity="0.65"/>'
                      for p, i in zip(scaled, chosen))
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="700" height="310" viewBox="0 0 700 310"><rect width="700" height="310" fill="white"/>{circles}</svg>'
    return Response(svg, media_type="image/svg+xml")


@app.post("/api/analysis/runs")
def create_run(body: RunRequest):
    report, _ = artifacts()
    try:
        result = execute_model(body.task_type, body.question)
    except llm_agent.ModelUnavailable as error:
        result = {"status": "MODEL_UNAVAILABLE", "reason": str(error)}
    if result["status"] == "SUCCESS" and any(item["status"] != "SUCCESS" for item in result["results"]):
        result["status"] = next(item["status"] for item in result["results"] if item["status"] != "SUCCESS")
        result["reason"] = next(item["reason"] for item in result["results"] if item["status"] != "SUCCESS")
    if result["status"] == "SUCCESS":
        try:
            explanation = llm_agent.explain(body.question, {"task_type": body.task_type,
                "results": result["results"][:12], "total_result_count": len(result["results"]),
                "model_version": report["model_version"],
                "split": report["split"], "limitations": report["limitations"]})
            result["agent_answer"] = explanation["answer"]
            result["explanation_request_id"] = explanation["request_id"]
        except llm_agent.ModelUnavailable as error:
            result["status"], result["reason"] = "MODEL_UNAVAILABLE", str(error)
    run_id = uuid.uuid4().hex
    stage = ("registered" if result["status"] == "SUCCESS" else
             "model_request" if result["status"] == "MODEL_UNAVAILABLE" else
             "tool_execution" if result.get("results") else "input_validation")
    record = {"analysis_run_id": run_id, "status": result["status"],
              "stage": stage,
              "reason": result.get("reason"), "question": body.question,
              "task_type": body.task_type, "result": result, **metadata(report)}
    RUNS.mkdir(exist_ok=True)
    (RUNS / f"{run_id}.json").write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"analysis_run_id": run_id, "status": record["status"]}


@app.get("/api/analysis/runs/{run_id}")
def run_status(run_id: str):
    return read_run(run_id)


@app.get("/api/analysis/runs/{run_id}/report")
def run_report(run_id: str):
    run = read_run(run_id)
    report, _ = artifacts()
    if run["status"] != "SUCCESS":
        raise HTTPException(409, run["reason"] or "任务未完成")
    body = {**report, "analysis_run_id": run_id, "query": run["result"]}
    if run["task_type"] == "reduction":
        selected = run["result"]["results"][0]["algorithm"]
        body["reductions"] = {entry["algorithm"]: {**entry["result"],
                                                    "parameters": entry["parameters"],
                                                    "model_version": entry["model_version"],
                                                    "resource_usage": entry["resource_usage"]}
                              for entry in run["result"]["results"]}
        body["reduction"] = body["reductions"][selected]
    return body


def readable_report(run_id: str) -> str:
    run = read_run(run_id)
    if run["status"] != "SUCCESS":
        raise HTTPException(409, run.get("reason") or "任务未完成")
    report, _ = artifacts()

    def cell(value):
        return escape(str(value if value is not None else "—"))

    def table(headers, rows):
        head = "".join(f"<th>{cell(item)}</th>" for item in headers)
        body = "".join("<tr>" + "".join(f"<td>{cell(item)}</td>" for item in row) + "</tr>" for row in rows)
        return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"

    split = report["split"]
    source = table(["项目", "内容"], [
        ("本次问题", run["question"]),
        ("任务 ID", run_id),
        ("来源清洗任务", report["source_run_id"]),
        ("数据版本", report["input_data_version"]),
        ("清洗规则版本", report["rule_version"]),
        ("评价口径版本", report["metric_version"]),
        ("模型版本", report["model_version"]),
        ("训练截止 T1", split["t1"][:10] + "（UTC）"),
        ("验证截止 T2", split["t2"][:10] + "（UTC）"),
        ("训练 / 验证 / 测试评分数", f'{split["train"]:,} / {split["valid"]:,} / {split["test"]:,}'),
    ])

    task_rows = []
    algorithm_names = {"logistic_regression": "逻辑回归", "decision_tree": "决策树",
                       "kmeans": "K-Means", "dbscan": "DBSCAN", "pca": "PCA",
                       "truncated_svd": "Truncated SVD"}
    for item in run["result"].get("results", []):
        result = item.get("result") or {}
        algorithm = algorithm_names.get(item.get("algorithm"), item.get("algorithm", "—"))
        if run["task_type"] == "classification":
            predicted = "高分（≥4 分）" if result.get("predicted_class") == 1 else "低分（<4 分）"
            probability = result.get("positive_probability")
            finding = f'用户 {item.get("user_id")} / 电影 {item.get("movie_id")}；预测 {predicted}；高分概率 {probability:.1%}' if probability is not None else "未返回预测概率"
        elif run["task_type"] == "clustering":
            finding = f'用户 {item.get("user_id")}；{cluster_title(result)}'
        else:
            compare_name = algorithm_names.get(result.get("comparison_algorithm"), "K-Means")
            finding = (f'维数 {result.get("original_dimensions", "—")} → {result.get("reduced_dimensions", "—")}；'
                       f'解释方差比例 {result.get("explained_variance", "—")}；'
                       f'重构误差 {result.get("reconstruction_rmse", "—")}；'
                       f'对照聚类 {compare_name} {result.get("comparison_parameters", {})}')
        task_rows.append((algorithm, "成功" if item.get("status") == "SUCCESS" else item.get("status", "—"), finding))
    task = table(["算法", "状态", "本次结果"], task_rows)

    classification = table(["算法", "准确率", "F1", "ROC-AUC", "Log Loss"], [
        (algorithm_names[name], *(details["test_metrics"].get(key, "—") for key in ("accuracy", "f1", "roc_auc", "log_loss")))
        for name, details in report["classification"].items()
    ])
    clustering = table(["算法", "群体数", "轮廓系数", "噪声比例"], [
        (algorithm_names[name], *(details["metrics"].get(key, "—") for key in ("cluster_count", "silhouette", "noise_ratio")))
        for name, details in report["clustering"].items()
    ])
    reduction = table(["算法", "原维数 → 目标维数", "解释方差比例", "重构 RMSE", "聚类一致性 ARI / NMI"], [
        (algorithm_names[name], f'{details["original_dimensions"]} → {details["reduced_dimensions"]}',
         details["explained_variance"], details["reconstruction_rmse"],
         f'{details["clustering_comparison"]["ari"]} / {details["clustering_comparison"]["nmi"]}')
        for name, details in report["reduction"].items()
    ])
    selection = table(["任务 / 算法", "选型依据", "实际配置"], [
        ("分类 / 逻辑回归", "时间验证期 ROC-AUC 最大", f'{report["classification"]["logistic_regression"]["selected"]}；验证 ROC-AUC {report["classification"]["logistic_regression"]["validation_metrics"]["roc_auc"]}'),
        ("分类 / 决策树", "时间验证期 ROC-AUC 最大", f'{report["classification"]["decision_tree"]["selected"]}；验证 ROC-AUC {report["classification"]["decision_tree"]["validation_metrics"]["roc_auc"]}'),
        ("聚类 / K-Means", "时间验证期评分误差最低；群体仍由训练期画像拟合", f'k={report["clustering"]["kmeans"]["parameters"]["n_clusters"]}；验证误差 {report["clustering"]["kmeans"]["validation_selection"][str(report["clustering"]["kmeans"]["parameters"]["n_clusters"])]}'),
        ("聚类 / DBSCAN", "时间验证期评分误差最低；群体仍由训练期画像拟合",
         f'eps={report["clustering"]["dbscan"]["parameters"]["eps"]}, min_samples={report["clustering"]["dbscan"]["parameters"]["min_samples"]}；验证误差 {report["clustering"]["dbscan"]["validation_selection"][str(report["clustering"]["dbscan"]["parameters"]["eps"])]}'),
        ("降维 / PCA、Truncated SVD", "同一训练期画像上的两种降维方法对照", "均降至 2 维"),
    ])
    limitations = "".join(f"<li>{cell(item)}</li>" for item in report["limitations"])
    agent_answer = (f'<h2>DeepSeek 大模型解读</h2><p>{cell(run["result"]["agent_answer"])}</p>'
                    if run["result"].get("agent_answer") else "")
    run_specific_reduction = ""
    if run["task_type"] == "reduction":
        comparison_rows = []
        for item in run["result"].get("results", []):
            values = item.get("result") or {}
            pair = values.get("clustering_comparison") or {}
            before, after = pair.get("before") or {}, pair.get("after") or {}
            comparison_rows.append((algorithm_names.get(item.get("algorithm"), item.get("algorithm")),
                                    algorithm_names.get(values.get("comparison_algorithm"), "K-Means"),
                                    values.get("comparison_parameters"), before.get("silhouette"),
                                    after.get("silhouette"), pair.get("ari"), pair.get("nmi"),
                                    item.get("resource_usage", {}).get("fit_seconds")))
        run_specific_reduction = ("<h2>本次降维与聚类对照</h2>" +
            table(["降维算法", "对照聚类", "聚类参数", "压缩前轮廓系数", "压缩后轮廓系数", "ARI", "NMI", "拟合秒数"], comparison_rows))
    return f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>MovieLens 迭代二评价报告</title>
<style>body{{font:16px/1.65 system-ui,"Microsoft YaHei",sans-serif;color:#17253b;background:#f4f7fb;margin:0}}main{{max-width:960px;margin:32px auto;padding:34px 42px;background:white;box-shadow:0 8px 32px #1e355014}}h1{{font-size:28px;margin:0 0 6px}}h2{{font-size:20px;margin:32px 0 10px;border-left:4px solid #3069d3;padding-left:10px}}p{{margin:6px 0 18px;color:#526176}}table{{border-collapse:collapse;width:100%;font-size:14px;margin:10px 0 24px}}th,td{{border:1px solid #dfe6f0;padding:9px 11px;text-align:left;vertical-align:top}}th{{background:#eef3fb}}tr:nth-child(even){{background:#fafcff}}li{{margin:5px 0}}small{{color:#66768a}}@media print{{body{{background:white}}main{{margin:0;box-shadow:none;padding:0}}}}</style></head><body><main>
<h1>MovieLens 1M · 迭代二评价报告</h1><p>本报告由已登记的数据、模型和本次分析结果生成。</p>
<h2>本次分析</h2>{task}{agent_answer}{run_specific_reduction}<h2>数据来源与时间切分</h2>{source}
<h2>算法选择与配置</h2>{selection}
<h2>分类模型测试集评价</h2><p>分类目标：在发生评分时，判断评分是否至少为 4 分。</p>{classification}
<p>准确率、F1 和 ROC-AUC 越高越好；Log Loss 越低越好。本次测试集上决策树的 ROC-AUC 略高于逻辑回归。</p>
<h2>用户聚类评价</h2><p>群体来自训练期用户画像；轮廓系数表示几何分离程度。</p>{clustering}
<h2>训练时基线降维对照（K-Means）</h2><p>两种方法都把 21 维用户画像压缩至 2 维；ARI / NMI 衡量与原始聚类的一致性。本次问题若指定其他聚类方法，请看上方“本次降维与聚类对照”。</p>{reduction}
<p>解释方差比例、ARI、NMI 越高越好；重构 RMSE 越低越好。本次 PCA 在这几项上优于 Truncated SVD。</p>
<h2>适用限制</h2><ul>{limitations}</ul><small>任务 ID：{cell(run_id)} · 数据版本：{cell(report["input_data_version"])}</small>
</main></body></html>'''


@app.get("/api/analysis/runs/{run_id}/report/view")
def view_report(run_id: str):
    return Response(readable_report(run_id), media_type="text/html; charset=utf-8")


@app.get("/api/analysis/runs/{run_id}/report/download")
def download_report(run_id: str):
    return Response(readable_report(run_id), media_type="text/html; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="iteration2-report-{run_id}.html"'})


@app.post("/api/analysis/runs/{run_id}/ask")
def ask(run_id: str, body: QuestionRequest):
    run = read_run(run_id)
    report, _ = artifacts()
    if run["status"] != "SUCCESS":
        raise HTTPException(409, "任务尚未成功，不能基于结果追问")
    try:
        reply = llm_agent.explain(body.message, {"original_question": run["question"],
            "registered_result": {**run["result"], "results": run["result"]["results"][:12],
                                  "total_result_count": len(run["result"]["results"])},
            "report": {"input_data_version": report["input_data_version"],
            "model_version": report["model_version"], "split": report["split"],
            "limitations": report["limitations"]}}, followup=True)
    except llm_agent.ModelUnavailable as error:
        return {"status": "MODEL_UNAVAILABLE", "reason": str(error)}
    return {"status": "SUCCESS", "answer": reply["answer"], "evidence": "run.result, report",
            "agent_provider": "DeepSeek", "agent_model": reply["model"],
            "model_version": report["model_version"], "hypotheses_verified": False}
