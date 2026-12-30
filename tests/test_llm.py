from types import SimpleNamespace as NS

import pytest

from tenk.llm import CachedChat, CacheMiss, GroqChat


class Recorder:
    def __init__(self, reply):
        self.reply, self.seen = reply, []

    def chat(self, messages, tools):
        self.seen.append(messages)
        return self.reply


def test_cache_live_then_replay(tmp_path):
    inner = Recorder({"content": "hello", "error": None, "usage": [5, 1], "tool_calls": []})
    msgs = [{"role": "user", "content": "hi"}]
    live = CachedChat(inner, tmp_path / "cache.json", "m", mode="live")
    assert live.chat(msgs, []) == live.chat(msgs, []) == inner.reply         # second call served from cache
    assert len(inner.seen) == 1
    replay = CachedChat(None, tmp_path / "cache.json", "m", mode="replay")
    assert replay.chat(msgs, [])["content"] == "hello"
    with pytest.raises(CacheMiss):
        replay.chat([{"role": "user", "content": "something new"}], [])


openai = pytest.importorskip("openai")
httpx = pytest.importorskip("httpx")


def api_error(cls, status, message, headers=None):
    request = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    return cls(message, response=httpx.Response(status, request=request, headers=headers or {}), body=None)


def groq(*outcomes, models=("qwen/qwen3.8-27b",)):
    """GroqChat whose HTTP client returns or raises the given outcomes in order (no network)."""
    chat = GroqChat("old/model", api_key="test-key", min_interval=0)
    queue = list(outcomes)

    def create(**kwargs):
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item
    chat.client = NS(chat=NS(completions=NS(create=create)),
                     models=NS(list=lambda: NS(data=[NS(id=m) for m in models])))
    return chat


def completion(content="", calls=()):
    tool_calls = [NS(id=f"call_{i}", function=NS(name=n, arguments=a)) for i, (n, a) in enumerate(calls)] or None
    return NS(choices=[NS(message=NS(content=content, tool_calls=tool_calls))],
              usage=NS(prompt_tokens=900, completion_tokens=40))


def test_parses_tool_calls_and_usage():
    out = groq(completion(calls=[("query_metrics", '{"sql": "SELECT 1"}')])).chat([], [])
    assert out == {"content": "", "error": None, "usage": [900, 40],
                   "tool_calls": [{"id": "call_0", "name": "query_metrics", "arguments": '{"sql": "SELECT 1"}'}]}


def test_malformed_tool_call_becomes_an_error_result():
    bad = api_error(openai.BadRequestError, 400, "Error code: 400 - tool_use_failed: failed_generation")
    out = groq(bad).chat([], [])
    assert out["error"].startswith("malformed tool call") and out["tool_calls"] == []


def test_retired_model_lists_alternatives():
    gone = api_error(openai.NotFoundError, 404, "The model `old/model` does not exist")
    with pytest.raises(RuntimeError, match="Available: qwen/qwen3.8-27b. Set TENK_MODEL"):
        groq(gone).chat([], [])


def test_rate_limit_is_retried():
    limited = api_error(openai.RateLimitError, 429, "Rate limit reached: requests per minute", {"retry-after": "0"})
    assert groq(limited, completion("ok")).chat([], [])["content"] == "ok"
