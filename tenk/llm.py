"""LLM access: a Groq (OpenAI-compatible) client and a content-hash cache with live / replay modes.

Replay mode answers only from the cache and fails on a miss, so CI can re-run the evaluation without an API key
and any change to prompts, tools or retrieved context shows up as a cache miss instead of a silent difference.
"""
import hashlib
import json
import os
import random
import threading
import time
from pathlib import Path

GROQ_BASE_URL = "https://api.groq.com/openai/v1"
DEFAULT_MODEL = os.environ.get("TENK_MODEL", "qwen/qwen3.8-27b")


class CacheMiss(RuntimeError):
    pass


class GroqChat:
    def __init__(self, model=DEFAULT_MODEL, api_key=None, max_tokens=1024, min_interval=2.1):
        from openai import OpenAI                                   # imported lazily: tests don't need it
        key = api_key or os.environ.get("GROQ_API_KEY")
        if not key:
            raise RuntimeError("Set GROQ_API_KEY (free key from console.groq.com) or use replay mode.")
        self.client = OpenAI(api_key=key, base_url=GROQ_BASE_URL)
        self.model, self.max_tokens = model, max_tokens
        self.min_interval, self._last = min_interval, 0.0            # pacing: stay under the free tier's RPM limit

    def _extra(self):
        if self.model.startswith("qwen/"):
            return {"extra_body": {"reasoning_format": "hidden"}}      # reasoning model: hide its thinking
        return {"reasoning_effort": "low"} if self.model.startswith("openai/") else {}

    def _available(self):
        try:
            return sorted(m.id for m in self.client.models.list().data)
        except Exception:
            return []

    def chat(self, messages, tools):
        from openai import BadRequestError, NotFoundError, RateLimitError
        for attempt in range(6):
            wait = self.min_interval - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
            try:
                r = self.client.chat.completions.create(model=self.model, messages=messages, tools=tools,
                                                        tool_choice="auto", temperature=0,
                                                        max_tokens=self.max_tokens, **self._extra())
                latency = round(time.monotonic() - self._last, 2)       # the API call only, not pacing or retries
                break
            except RateLimitError as e:
                wait = float(e.response.headers.get("retry-after", 10 * (attempt + 1)))
                if wait > 600 or "per day" in str(e).lower():
                    raise RuntimeError(f"Groq daily limit for {self.model}; cached calls are kept. {str(e)[:200]}")
                time.sleep(wait * (1 + random.random() * 0.2))
            except NotFoundError as e:                                   # Groq retires models over time
                raise RuntimeError(f"Groq model {self.model!r} not found. Available: {', '.join(self._available())}. "
                                   "Set TENK_MODEL to one of them (and the same in .github/workflows/ci.yml).") from e
            except BadRequestError as e:
                if "tool_use_failed" in str(e) or "failed_generation" in str(e):
                    return {"content": "", "tool_calls": [], "usage": [0, 0],
                            "error": "malformed tool call: " + str(e)[:200]}
                raise
        else:
            raise RuntimeError("rate limited 6 times in a row")
        m = r.choices[0].message
        return {"content": m.content or "", "error": None, "usage": [r.usage.prompt_tokens, r.usage.completion_tokens],
                "latency_s": latency,
                "tool_calls": [{"id": tc.id, "name": tc.function.name, "arguments": tc.function.arguments}
                               for tc in (m.tool_calls or [])]}


class CachedChat:
    """Wraps a chat client. mode='live': serve from cache, else call and store. mode='replay': cache only."""

    def __init__(self, inner, path: Path, model: str, mode: str = "live"):
        self.inner, self.path, self.model, self.mode = inner, Path(path), model, mode
        self.cache = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}
        self.hits = self.misses = 0
        self.lock = threading.Lock()

    def key(self, messages, tools):
        return hashlib.md5(json.dumps([self.model, messages, tools], sort_keys=True, default=str).encode()).hexdigest()

    def chat(self, messages, tools):
        k = self.key(messages, tools)
        if k in self.cache:
            self.hits += 1
            return self.cache[k]
        if self.mode == "replay" or self.inner is None:
            raise CacheMiss("replay mode: this exact LLM call is not cached (prompt, tools or context changed)")
        self.misses += 1
        out = self.inner.chat(messages, tools)
        with self.lock:                                  # failures are cached too, so replay reproduces the live run
            self.cache[k] = out
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.cache, indent=0, sort_keys=True), encoding="utf-8", newline="\n")
        return out
