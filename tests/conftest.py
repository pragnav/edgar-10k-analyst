"""Shared fixtures: a fake SEC client over tests/fixtures and a warehouse + serving DB built from it (no network)."""
import json
from pathlib import Path

import duckdb
import pytest

from tenk.config import SEC_ARCHIVES, SEC_DATA
from tenk.ingest import ingest
from tenk.metrics import build_metrics, build_serving

FIXTURES = Path(__file__).parent / "fixtures"
TENK_ACCESSION = "0000019617-25-000270"


class FakeSecClient:
    """Serves fixture files for the URLs the pipeline requests and counts first-time fetches like the real client."""

    def __init__(self):
        self.routes = {
            f"{SEC_DATA}/submissions/CIK0000019617.json": "submissions_JPM.json",
            f"{SEC_DATA}/api/xbrl/companyfacts/CIK0000019617.json": "companyfacts_JPM.json",
            f"{SEC_ARCHIVES}/19617/{TENK_ACCESSION.replace('-', '')}/jpm-20241231.htm": "tenk_JPM.htm",
        }
        self.cache, self.network_calls = {}, 0

    def get_text(self, url):
        if url not in self.cache:
            self.network_calls += 1
            self.cache[url] = (FIXTURES / self.routes[url]).read_text(encoding="utf-8")
        return self.cache[url]

    def get_json(self, url):
        return json.loads(self.get_text(url))


@pytest.fixture
def client():
    return FakeSecClient()


@pytest.fixture
def warehouse(tmp_path, client):
    con = duckdb.connect(str(tmp_path / "warehouse.duckdb"))
    ingest(con, client, tickers=["JPM"])
    build_metrics(con)
    yield con
    con.close()


@pytest.fixture
def serving_path(tmp_path, warehouse):
    path = tmp_path / "serving.duckdb"
    build_serving(warehouse, path)
    return path
