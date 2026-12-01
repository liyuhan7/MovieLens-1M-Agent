"""Exercise the published real-data graph through its FastAPI routes."""
import re
from unittest.mock import patch

from fastapi.testclient import TestClient

from iteration3 import app as service


def run(client, **payload):
    response = client.post("/api/graph/runs", json=payload)
    assert response.status_code == 200, response.text
    return response.json()


def verify_navigation(client):
    current = "/iteration3"
    for destination in ("/", "/iteration3", "/"):
        response = client.get(current)
        assert response.status_code == 200
        assert 'href="/workspace.css"' in response.text
        navigation = response.text.split('aria-label="工作台切换">', 1)[1].split("</nav>", 1)[0]
        links = dict(re.findall(r'<a href="([^"]+)"( aria-current="page")?>', navigation))
        assert set(links) == {"/", "/iteration3"}
        assert [url for url, active in links.items() if active] == [current]
        current = next(url for url, active in links.items() if not active)
        assert current == destination
    stylesheet = client.get("/workspace.css")
    assert stylesheet.status_code == 200 and stylesheet.headers["content-type"].startswith("text/css")


def verify():
    with TestClient(service.app) as client:
        verify_navigation(client)
        graph = client.get("/api/graph/status").json()
        assert graph["status"] == "READY", graph
        assert graph["validation"]["passed"]
        assert graph["relations"]["RATED"] == graph["split"]["train"]
        # The shipped dataset cutoff is recorded in both formats.
        assert graph["validation"]["max_rating_timestamp"] <= 1009843200
        assert client.get("/iteration3/site.js").status_code == 200
        assert client.get("/iteration3/site.css").status_code == 200

        recommendation = run(client, task="recommend", user_id=344, count=10, exclude_genres=["Horror"])
        assert recommendation["status"] == "SUCCESS", recommendation
        assert len(recommendation["results"]) == 2
        tools = service.tools_ready()
        user = tools.user_index[344]
        seen = {int(tools.movie_ids[i]) for i in tools.graph["ratings"][user].indices}
        for result in recommendation["results"]:
            assert len(result["movies"]) == 10
            assert result["graph_version"] == graph["graph_version"]
            for movie in result["movies"]:
                assert movie["movie_id"] not in seen and "Horror" not in movie["genres"]
                assert movie["evidence"]
                for entry in movie["evidence"]:
                    historical = tools.movie_index[entry["history_movie"]["movie_id"]]
                    assert tools.graph["ratings"][user, historical] == entry["rating"] >= 4
                    for witness in entry.get("co_rating_witnesses", []):
                        person = tools.user_index[witness["user_id"]]
                        candidate = tools.movie_index[movie["movie_id"]]
                        assert tools.graph["ratings"][person, historical] == witness["history_movie_rating"] >= 4
                        assert tools.graph["ratings"][person, candidate] == witness["candidate_movie_rating"] >= 4

        community = run(client, task="community", movie_id=1, communities=8)
        assert community["status"] == "SUCCESS", community
        for result in community["results"]:
            assert len(result["communities"]) == 8
            assert any(node["movie_id"] == 1 for node in result["subgraph"]["nodes"])
        ranking = run(client, task="link", movie_id=1, count=10)
        assert ranking["status"] == "SUCCESS", ranking
        assert len(ranking["results"]) == 2
        for result in ranking["results"]:
            assert abs(result["metrics"]["probability_mass"] - 1) < 1e-6
            assert len(result["movies"]) == 10 and all(row["movie_id"] != 1 for row in result["movies"])
        assert client.get("/api/graph/nodes/user/344").status_code == 200
        assert client.get("/api/graph/nodes/movie/1").status_code == 200
        assert client.get("/api/graph/nodes/genre/Action").status_code == 200
        assert client.get(f"/api/graph/runs/{ranking['run_id']}").json() == ranking
        assert client.get(f"/api/graph/runs/{ranking['run_id']}/download").json() == ranking

        evaluation = client.get("/api/graph/evaluation").json()
        assert evaluation["status"] == "SUCCESS"
        assert evaluation["graph_version"] == graph["graph_version"]
        assert all(len(items) == 2 for items in
                   [evaluation["test"][task] for task in ("recommend", "community", "link")])
        assert run(client, task="recommend", user_id=999999)["status"] == "UNKNOWN_ID"

        with patch.object(service, "tools_ready", side_effect=service.Unavailable(
                "VERSION_MISMATCH", "graph and input version differ")):
            failure = client.post("/api/graph/runs", json={"task": "link"})
            assert failure.status_code == 409 and failure.json()["status"] == "VERSION_MISMATCH"
        with patch.object(service.llm_agent, "_chat", side_effect=service.llm_agent.ModelUnavailable("unavailable")):
            unavailable = client.post("/api/graph/runs", json={"task": "recommend", "question": "推荐电影"})
            assert unavailable.status_code == 503 and unavailable.json()["status"] == "MODEL_UNAVAILABLE"
        tool_call = {"tool_calls": [{"function": {"name": "content_tool", "arguments":
                                                  '{"user_id":344,"count":3,"exclude_genres":["Horror"]}'}}]}
        # Simulate only the LLM response. The recommendations still use the real graph.
        with patch.object(service.llm_agent, "_chat", return_value=(tool_call, "test", "test")):
            parsed = run(client, task="recommend", question="给用户344推荐三部电影，排除恐怖片")
            assert parsed["status"] == "SUCCESS" and len(parsed["results"]) == 2
            assert all(len(result["movies"]) == 3 for result in parsed["results"])
        print("Graph, 6 tools, evidence, 3 node types, reports and failure responses: PASS")
        print("Graph version:", graph["graph_version"])
        for task in (recommendation, community, ranking):
            print(task["task"], task["run_id"])


if __name__ == "__main__":
    verify()
