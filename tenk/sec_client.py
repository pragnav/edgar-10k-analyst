"""A polite SEC EDGAR client: identity header, rate limit, retries with backoff, on-disk cache."""
import hashlib
import json
import time
from pathlib import Path

import requests


class SecClient:
    def __init__(self, user_agent: str, cache_dir: Path, min_interval: float = 0.15, max_retries: int = 5,
                 session=None):
        self.headers = {"User-Agent": user_agent, "Accept-Encoding": "gzip, deflate"}
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.min_interval = min_interval          # SEC allows 10 requests/second; stay under it
        self.max_retries = max_retries
        self.session = session or requests.Session()
        self._last = 0.0
        self.network_calls = 0

    def _cache_file(self, url: str) -> Path:
        return self.cache_dir / hashlib.md5(url.encode()).hexdigest()

    def get_bytes(self, url: str) -> bytes:
        path = self._cache_file(url)
        if path.exists():
            return path.read_bytes()
        for attempt in range(self.max_retries):
            wait = self.min_interval - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
            resp = self.session.get(url, headers=self.headers, timeout=60)
            self.network_calls += 1
            if resp.status_code == 200:
                tmp = path.with_suffix(".part")          # write then rename: a crash never leaves half a file
                tmp.write_bytes(resp.content)
                tmp.replace(path)
                return resp.content
            if resp.status_code in (429, 500, 502, 503, 504):
                retry_after = resp.headers.get("Retry-After", "")
                time.sleep(float(retry_after) if retry_after.replace(".", "", 1).isdigit() else 2 ** attempt)
                continue
            if resp.status_code == 403:
                raise RuntimeError(f"SEC returned 403 for {url}: SEC rejects User-Agents without a contact email. "
                                   "Set SEC_USER_AGENT='Your Name your.email@example.com'.")
            raise RuntimeError(f"SEC returned {resp.status_code} for {url}")
        raise RuntimeError(f"SEC kept failing after {self.max_retries} attempts: {url}")

    def get_json(self, url: str) -> dict:
        return json.loads(self.get_bytes(url))

    def get_text(self, url: str) -> str:
        return self.get_bytes(url).decode("utf-8", errors="replace")
