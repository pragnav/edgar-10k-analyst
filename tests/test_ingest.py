import duckdb
import pytest

import tenk.ingest as ingest_mod
from tenk.ingest import ingest, load_chunks
from tests.conftest import TENK_ACCESSION


def counts(con):
    return {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchall()[0][0]
            for t in ("companies", "filings", "facts", "chunks")}


def test_picks_latest_10k_not_10q_or_prospectus(warehouse):
    rows = warehouse.execute("SELECT accession, form, fiscal_year, url FROM filings").fetchall()
    assert rows == [(TENK_ACCESSION, "10-K", 2024,
                     "https://www.sec.gov/Archives/edgar/data/19617/000001961725000270/jpm-20241231.htm")]


def test_rerun_is_idempotent(tmp_path, client):
    con = duckdb.connect(str(tmp_path / "w.duckdb"))
    first = ingest(con, client, tickers=["JPM"])
    before, calls = counts(con), client.network_calls
    second = ingest(con, client, tickers=["JPM"])
    assert first["facts"] == 12 and first["chunks"] == 5      # 12 us-gaap facts; dei facts are skipped
    assert second == {"companies": 0, "filings": 0, "facts": 0, "chunks": 0, "filings_chunked": 0}
    assert counts(con) == before and client.network_calls == calls


def test_chunker_version_change_rebuilds_chunks(warehouse, client, monkeypatch):
    before = warehouse.execute("SELECT chunk_id, text FROM chunks ORDER BY 1").fetchall()
    monkeypatch.setattr(ingest_mod, "CHUNKER_VERSION", "v-test")
    out = load_chunks(warehouse, client)
    assert out == {"chunks": len(before), "filings_chunked": 1}
    assert warehouse.execute("SELECT chunk_id, text FROM chunks ORDER BY 1").fetchall() == before
    assert warehouse.execute("SELECT chunker_version FROM filings").fetchall() == [("v-test",)]


def test_failed_rechunk_rolls_back(warehouse, client, monkeypatch):
    before = warehouse.execute("SELECT chunk_id FROM chunks ORDER BY 1").fetchall()
    monkeypatch.setattr(ingest_mod, "CHUNKER_VERSION", "v-test")

    def boom(*args):
        raise RuntimeError("disk full")
    monkeypatch.setattr(ingest_mod, "_insert_ignore", boom)
    with pytest.raises(RuntimeError, match="disk full"):
        load_chunks(warehouse, client)
    assert warehouse.execute("SELECT chunk_id FROM chunks ORDER BY 1").fetchall() == before   # delete undone
    assert warehouse.execute("SELECT chunker_version FROM filings").fetchall() != [("v-test",)]
