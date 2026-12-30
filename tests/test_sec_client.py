import pytest

from tenk.sec_client import SecClient


class Response:
    def __init__(self, status, content=b"", headers=None):
        self.status_code, self.content, self.headers = status, content, headers or {}


class Session:
    def __init__(self, *responses):
        self.responses, self.calls = list(responses), []

    def get(self, url, headers, timeout):
        self.calls.append(headers)
        return self.responses.pop(0)


def test_retries_then_caches(tmp_path):
    session = Session(Response(429, headers={"Retry-After": "0"}), Response(200, b'{"ok": 1}'))
    client = SecClient("Test test@example.com", tmp_path, min_interval=0, session=session)
    assert client.get_json("https://data.sec.gov/x.json") == {"ok": 1}
    assert client.get_json("https://data.sec.gov/x.json") == {"ok": 1}       # from the disk cache
    assert client.network_calls == 2 and session.calls[0]["User-Agent"] == "Test test@example.com"


def test_403_explains_the_user_agent_rule(tmp_path):
    client = SecClient("no contact", tmp_path, min_interval=0, session=Session(Response(403)))
    with pytest.raises(RuntimeError, match="SEC_USER_AGENT"):
        client.get_text("https://www.sec.gov/x.htm")
    assert not list(tmp_path.iterdir())                                        # nothing cached on failure
