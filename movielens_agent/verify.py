"""End-to-end verification of the unified MovieLens Agent system."""
from unittest.mock import patch

from fastapi.testclient import TestClient

from movielens_agent import graph_tools, llm, server
from movielens_agent.provenance import ServiceUnavailable


def _post_run(client: TestClient, payload: dict) -> dict:
    res = client.post("/api/agent/runs", json=payload)
    assert res.status_code == 200, res.text
    return res.json()


def verify() -> None:
    with TestClient(server.app) as client:
        # 1. Unified UI assets & zero stage labels
        html = client.get("/")
        assert html.status_code == 200
        css = client.get("/assets/app.css")
        js = client.get("/assets/app.js")
        assert css.status_code == 200 and css.headers["content-type"].startswith("text/css")
        assert js.status_code == 200
        for text in (html.text, js.text):
            for forbidden in ("迭代一", "迭代二", "迭代三"):
                assert forbidden not in text, f"Unexpected stage label: {forbidden}"

        # 2. Three-layer lineage status
        sys_status = client.get("/api/system/status").json()
        assert sys_status["status"] == "READY", sys_status
        assert sys_status["cleaning"]["status"] == "READY"
        assert sys_status["analytics"]["status"] == "READY"
        assert sys_status["graph"]["status"] == "READY"
        assert sys_status["graph"]["validation"]["passed"] is True
        assert sys_status["graph"]["validation"]["max_rating_timestamp"] <= 1009843200

        # 3. Cleaning report & real samples
        clean_rep = client.get("/api/cleaning/report")
        assert clean_rep.status_code == 200
        assert clean_rep.json()["row_change"]["ratings"]["clean"] == 988345
        for tbl in ("ratings", "users", "movies"):
            samp = client.get(f"/api/cleaning/samples?table={tbl}&limit=5")
            assert samp.status_code == 200 and len(samp.json()["rows"]) == 5

        # 4. All 7 capabilities with automatic dual-algorithm pairing
        r_clean = _post_run(client, {"task": "cleaning", "table": "all"})
        assert r_clean["status"] == "SUCCESS"
        assert r_clean["tasks"][0]["cleaning"]["dataset_composite"]["clean"] == 99.97

        r_cls = _post_run(client, {"task": "classification", "user_id": 344, "movie_id": 1})
        assert r_cls["status"] == "SUCCESS" and len(r_cls["tasks"][0]["results"]) == 2

        r_clu = _post_run(client, {"task": "clustering", "user_ids": [344]})
        assert r_clu["status"] == "SUCCESS" and len(r_clu["tasks"][0]["results"]) == 2

        r_red = _post_run(client, {"task": "reduction", "dimensions": 2})
        assert r_red["status"] == "SUCCESS" and len(r_red["tasks"][0]["results"]) == 2
        for alg in ("pca", "truncated_svd"):
            svg = client.get(r_red["tasks"][0]["plot_urls"][alg])
            assert svg.status_code == 200 and svg.headers["content-type"].startswith("image/svg+xml")

        r_rec = _post_run(client, {"task": "recommend", "user_id": 344, "count": 10, "exclude_genres": ["Horror"]})
        assert r_rec["status"] == "SUCCESS" and len(r_rec["tasks"][0]["results"]) == 2
        tools = graph_tools.tools_ready()
        user_pos = tools.user_index[344]
        seen = {int(tools.movie_ids[i]) for i in tools.graph["ratings"][user_pos].indices}
        for item in r_rec["tasks"][0]["results"]:
            assert len(item["movies"]) == 10
            for movie in item["movies"]:
                assert movie["movie_id"] not in seen and "Horror" not in movie["genres"]
                assert movie["evidence"]
                for ev in movie["evidence"]:
                    hist_pos = tools.movie_index[ev["history_movie"]["movie_id"]]
                    assert tools.graph["ratings"][user_pos, hist_pos] == ev["rating"] >= 4

        r_com = _post_run(client, {"task": "community", "movie_id": 1})
        assert r_com["status"] == "SUCCESS" and len(r_com["tasks"][0]["results"]) == 2
        for item in r_com["tasks"][0]["results"]:
            assert any(n["movie_id"] == 1 for n in item["subgraph"]["nodes"])

        r_lnk = _post_run(client, {"task": "link", "movie_id": 1, "count": 10})
        assert r_lnk["status"] == "SUCCESS" and len(r_lnk["tasks"][0]["results"]) == 2
        for item in r_lnk["tasks"][0]["results"]:
            assert abs(item["metrics"]["probability_mass"] - 1.0) < 1e-6

        # 5. Standalone tools & report export
        assert client.post("/api/tools/predict", json={"user_id": 344, "movie_id": 1, "algorithm": "decision_tree"}).json()["status"] == "SUCCESS"
        assert client.get("/api/tools/cluster/344?algorithm=kmeans").json()["status"] == "SUCCESS"
        ev_rep = client.get("/api/tools/graph/evaluation").json()
        assert ev_rep["status"] == "SUCCESS" and ev_rep["graph_version"] == sys_status["graph"]["graph_version"]

        dl = client.get(f"/api/agent/runs/{r_rec['run_id']}/download")
        assert dl.status_code == 200
        for forbidden in ("迭代一", "迭代二", "迭代三"):
            assert forbidden not in dl.text

        # 6. Cross-layer entity inspector
        u_ent = client.get("/api/agent/entity/user/344")
        assert u_ent.status_code == 200 and u_ent.json()["groups"] and u_ent.json()["recent_ratings"]
        m_ent = client.get("/api/agent/entity/movie/1")
        assert m_ent.status_code == 200 and m_ent.json()["related"]
        g_ent = client.get("/api/agent/entity/genre/Action")
        assert g_ent.status_code == 200 and g_ent.json()["movie_count"] > 0

        # 7. Boundary & gating failures
        assert _post_run(client, {"task": "recommend", "user_id": 999999})["status"] == "UNKNOWN_ID"
        with patch.object(graph_tools, "tools_ready", side_effect=ServiceUnavailable("VERSION_MISMATCH", "版本不一致")):
            blocked = client.post("/api/agent/runs", json={"task": "recommend", "user_id": 344})
            assert blocked.status_code == 409 and blocked.json()["status"] == "VERSION_MISMATCH"
        with patch.object(llm, "_chat", side_effect=llm.ModelUnavailable("missing key")):
            unavail = client.post("/api/agent/runs", json={"question": "给用户 344 推荐电影"})
            assert unavail.status_code == 503 and unavail.json()["status"] == "MODEL_UNAVAILABLE"

        # 8. Natural-language multi-task routing + grounded follow-up
        multi_calls = {
            "tool_calls": [
                {"function": {"name": "kmeans_cluster_tool", "arguments": '{"user_ids":[344]}'}},
                {"function": {"name": "content_recommend_tool", "arguments": '{"user_id":344,"count":3,"exclude_genres":["Horror"]}'}},
            ]
        }
        answer_msg = {"content": "已完成用户 344 的双算法分群与双算法推荐对照。"}
        with patch.object(llm, "_chat", side_effect=[(multi_calls, "req-plan", "deepseek-flash"), (answer_msg, "req-exp", "deepseek-flash")]):
            nl = _post_run(client, {"question": "分析用户 344 属于什么群体，并推荐 3 部非恐怖电影"})
            assert nl["status"] == "SUCCESS" and len(nl["tasks"]) == 2
            assert nl["tasks"][0]["task"] == "clustering" and len(nl["tasks"][0]["results"]) == 2
            assert nl["tasks"][1]["task"] == "recommend" and len(nl["tasks"][1]["results"]) == 2

        with patch.object(llm, "_chat", return_value=({"content": "基于已登记结果，两种推荐算法均排除了恐怖片。"}, "req-ask", "deepseek-flash")):
            ask = client.post(f"/api/agent/runs/{nl['run_id']}/ask", json={"question": "是否排除了恐怖片？"})
            assert ask.status_code == 200 and ask.json()["hypotheses_verified"] is False

        print("Unified MovieLens Agent verification: PASS")
        print("Data version:", sys_status["cleaning"]["data_version"])
        print("Model version:", sys_status["analytics"]["model_version"])
        print("Graph version:", sys_status["graph"]["graph_version"])


if __name__ == "__main__":
    verify()
