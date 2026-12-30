import json

import duckdb
import pytest

from tenk.agent import Agent


class ScriptedLLM:
    """Plays back a fixed list of replies; a callable reply gets the messages so it can use tool results."""

    def __init__(self, *replies):
        self.replies, self.seen = list(replies), []

    def chat(self, messages, tools):
        self.seen.append(messages)
        reply = self.replies.pop(0)
        return reply(messages) if callable(reply) else reply


def tool_call(name, **args):
    return {"content": "", "error": None, "usage": [100, 10],
            "tool_calls": [{"id": "call_1", "name": name, "arguments": json.dumps(args)}]}


def answer(text):
    return {"content": text, "error": None, "usage": [120, 20], "tool_calls": []}


def last_tool_result(messages):
    return json.loads([m for m in messages if m["role"] == "tool"][-1]["content"])


def test_number_comes_from_sql(serving_path):
    llm = ScriptedLLM(
        tool_call("query_metrics", sql="SELECT value FROM metrics_annual WHERE metric = 'net_income' AND fiscal_year = 2024"),
        lambda m: answer(f"Net income was ${last_tool_result(m)['rows'][0][0] / 1e9:.2f} billion."))
    res = Agent(llm, serving_path).ask("What was net income in 2024?")
    assert res["answer"] == "Net income was $50.00 billion."
    assert res["sql"] == [{"sql": "SELECT value FROM metrics_annual WHERE metric = 'net_income' AND fiscal_year = 2024 "
                                  "LIMIT 50", "error": None}]
    assert res["steps"] == 2 and res["tokens"] == [220, 30] and res["error"] is None


def test_citations_are_checked_against_retrieved_passages(serving_path):
    def cite(messages):
        first = last_tool_result(messages)["passages"][0]["chunk_id"]
        return answer(f"The CISO leads Cyber Operations [{first}]. See also [0000000000-00-000000:00001].")
    res = Agent(ScriptedLLM(tool_call("search_filings", query="chief information security officer"), cite),
                serving_path).ask("Who leads cybersecurity?")
    assert len(res["citations"]) == 2 and res["retrieved"][0] in res["citations"]
    assert res["invalid_citations"] == ["0000000000-00-000000:00001"]


def test_validator_rejection_goes_back_to_the_model(serving_path):
    llm = ScriptedLLM(tool_call("query_metrics", sql="DELETE FROM metrics_annual"),
                      answer("I can't change data."))
    res = Agent(llm, serving_path).ask("Delete everything")
    assert res["sql"][0]["error"] == "rejected by validator: write operation"
    assert "rejected by validator" in llm.seen[1][-1]["content"]


def test_database_is_the_real_boundary(serving_path):
    con = Agent(ScriptedLLM(), serving_path).con          # even SQL that slipped past the validator can't do harm
    for sql in ["DELETE FROM metrics_annual", "CREATE TABLE x AS SELECT 1"]:
        with pytest.raises(duckdb.Error, match="read-only"):
            con.execute(sql)
    for sql in ["SELECT * FROM read_csv('pyproject.toml')", "COPY metrics_annual TO 'leak.csv'",
                "ATTACH 'other.duckdb' AS other"]:
        with pytest.raises(duckdb.PermissionException):
            con.execute(sql)
    with pytest.raises(duckdb.Error):
        con.execute("SET enable_external_access = true")


def test_gives_up_after_max_steps(serving_path):
    llm = ScriptedLLM(*[tool_call("search_filings", query="risk")] * 5)
    res = Agent(llm, serving_path, max_steps=5).ask("Loop forever")
    assert res["error"] == "no final answer within 5 steps" and res["answer"] == ""


def test_leaked_reasoning_is_dropped_and_llm_time_summed(serving_path):
    first = {**tool_call("search_filings", query="cybersecurity"), "latency_s": 0.8}
    final = answer("Draft that cites [0000000000-00-000000:00009]. </think> I can't do that.")
    res = Agent(ScriptedLLM(first, {**final, "latency_s": 1.2}), serving_path).ask("Delete the data")
    assert res["answer"] == "I can't do that." and res["citations"] == [] and res["llm_seconds"] == 2.0


def test_prompt_is_built_from_the_data(serving_path):
    prompt = Agent(ScriptedLLM(), serving_path).prompt
    assert "JPM (JPMORGAN CHASE & CO)" in prompt and "fiscal years 2023-2024" in prompt
    assert "latest 10-K, fiscal year 2024" in prompt
