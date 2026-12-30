import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
from fastapi.testclient import TestClient  # noqa: E402

from tenk.api import create_app  # noqa: E402


class FakeAgent:
    def ask(self, question):
        return {"question": question, "answer": "JPM earned $50.00 billion.", "citations": [],
                "invalid_citations": [], "sql": [{"sql": "SELECT 1 LIMIT 50", "error": None}], "searches": [],
                "steps": 2, "tokens": [220, 30], "error": None, "trace": [], "retrieved": []}


def test_health_works_without_data_or_keys():
    assert TestClient(create_app()).get("/health").json()["status"] == "ok"


def test_ask_returns_answer_with_evidence():
    body = TestClient(create_app(FakeAgent)).post("/ask", json={"question": "JPM net income 2024?"}).json()
    assert body["answer"] == "JPM earned $50.00 billion." and body["sql"][0]["sql"] == "SELECT 1 LIMIT 50"
    assert "trace" not in body


def test_bad_input_and_unavailable_agent():
    assert TestClient(create_app(FakeAgent)).post("/ask", json={"question": ""}).status_code == 422

    def no_data():
        raise RuntimeError("data/serving.duckdb not found")
    response = TestClient(create_app(no_data)).post("/ask", json={"question": "JPM net income 2024?"})
    assert response.status_code == 503 and "not found" in response.json()["detail"]
