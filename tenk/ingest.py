"""Raw layer: companies, filings, XBRL facts and 10-K text chunks, loaded idempotently into DuckDB."""
import hashlib
from datetime import date

import pandas as pd

from .config import BANKS, SEC_ARCHIVES, SEC_DATA
from .html_text import CHUNKER_VERSION, chunk, html_to_text, split_sections

DDL = [
    "CREATE TABLE IF NOT EXISTS companies (ticker VARCHAR PRIMARY KEY, cik INTEGER, name VARCHAR)",
    """CREATE TABLE IF NOT EXISTS filings (accession VARCHAR PRIMARY KEY, ticker VARCHAR, cik INTEGER, form VARCHAR,
       filing_date DATE, report_date DATE, fiscal_year INTEGER, primary_doc VARCHAR, url VARCHAR,
       chunker_version VARCHAR)""",
    """CREATE TABLE IF NOT EXISTS facts (fact_id VARCHAR PRIMARY KEY, ticker VARCHAR, cik INTEGER, taxonomy VARCHAR,
       concept VARCHAR, label VARCHAR, unit VARCHAR, period_start DATE, period_end DATE, value DOUBLE,
       accession VARCHAR, fy INTEGER, fp VARCHAR, form VARCHAR, filed DATE, frame VARCHAR)""",
    """CREATE TABLE IF NOT EXISTS chunks (chunk_id VARCHAR PRIMARY KEY, accession VARCHAR, ticker VARCHAR,
       fiscal_year INTEGER, section VARCHAR, seq INTEGER, text VARCHAR, content_hash VARCHAR)""",
]


def init_schema(con):
    for stmt in DDL:
        con.execute(stmt)


def _count(con, table):
    return con.execute(f"SELECT COUNT(*) FROM {table}").fetchall()[0][0]   # fetchall closes the result (DuckDB 2.x)


PRIMARY_KEYS = {"companies": "ticker", "filings": "accession", "facts": "fact_id", "chunks": "chunk_id"}


def _insert_ignore(con, table, df):
    """Insert rows whose primary key isn't there yet; returns how many were new (idempotent re-runs return 0)."""
    if df.empty:
        return 0
    df = df.drop_duplicates(subset=[PRIMARY_KEYS[table]])     # the same fact can appear twice in one payload
    before = _count(con, table)
    con.register("_incoming", df)
    con.execute(f"INSERT OR IGNORE INTO {table} ({', '.join(df.columns)}) SELECT * FROM _incoming")
    con.unregister("_incoming")
    return _count(con, table) - before


def latest_10k(submissions: dict):
    rec = submissions["filings"]["recent"]
    for i, form in enumerate(rec["form"]):
        if form == "10-K":
            return {k: rec[k][i] for k in ("accessionNumber", "filingDate", "reportDate", "primaryDocument")}
    return None


def load_filings(con, client, tickers):
    companies, filings = [], []
    for t in tickers:
        cik = BANKS[t]
        sub = client.get_json(f"{SEC_DATA}/submissions/CIK{cik:010d}.json")
        companies.append({"ticker": t, "cik": cik, "name": sub.get("name", t)})
        f = latest_10k(sub)
        if f is None:
            continue
        acc = f["accessionNumber"]
        filings.append({"accession": acc, "ticker": t, "cik": cik, "form": "10-K",
                        "filing_date": date.fromisoformat(f["filingDate"]),
                        "report_date": date.fromisoformat(f["reportDate"]),
                        "fiscal_year": int(f["reportDate"][:4]), "primary_doc": f["primaryDocument"],
                        "url": f"{SEC_ARCHIVES}/{cik}/{acc.replace('-', '')}/{f['primaryDocument']}",
                        "chunker_version": None})
    return {"companies": _insert_ignore(con, "companies", pd.DataFrame(companies)),
            "filings": _insert_ignore(con, "filings", pd.DataFrame(filings))}


def facts_rows(ticker, cik, companyfacts: dict):
    rows = []
    for concept, body in companyfacts.get("facts", {}).get("us-gaap", {}).items():
        for unit, items in body.get("units", {}).items():
            for it in items:
                key = "|".join(str(x) for x in (cik, concept, unit, it.get("start"), it["end"], it.get("accn"),
                                                it.get("fp"), it.get("form"), it.get("frame"), it["val"]))
                rows.append({"fact_id": hashlib.md5(key.encode()).hexdigest(), "ticker": ticker, "cik": cik,
                             "taxonomy": "us-gaap", "concept": concept, "label": body.get("label"), "unit": unit,
                             "period_start": it.get("start"), "period_end": it["end"], "value": float(it["val"]),
                             "accession": it.get("accn"), "fy": it.get("fy"), "fp": it.get("fp"),
                             "form": it.get("form"), "filed": it.get("filed"), "frame": it.get("frame")})
    df = pd.DataFrame(rows)
    if not df.empty:
        for col in ("period_start", "period_end", "filed"):
            df[col] = pd.to_datetime(df[col], errors="coerce")      # NaT -> NULL; DuckDB casts to DATE on insert
        df["fy"] = pd.to_numeric(df["fy"], errors="coerce").astype("Int64")
    return df


def load_facts(con, client, tickers):
    new = 0
    for t in tickers:
        cik = BANKS[t]
        new += _insert_ignore(con, "facts", facts_rows(t, cik, client.get_json(f"{SEC_DATA}/api/xbrl/companyfacts/CIK{cik:010d}.json")))
    return {"facts": new}


def load_chunks(con, client):
    """(Re)chunk every filing whose chunks were built by a different chunker version (or never built).
    Old chunks for that filing are replaced in one transaction, so a crash never leaves half a filing."""
    todo = con.execute("SELECT accession, ticker, fiscal_year, url FROM filings "
                       "WHERE chunker_version IS DISTINCT FROM ? ORDER BY ticker", [CHUNKER_VERSION]).fetchall()
    new = 0
    for acc, ticker, fy, url in todo:
        pieces = chunk(split_sections(html_to_text(client.get_text(url))))
        df = pd.DataFrame([{"chunk_id": f"{acc}:{c['seq']:05d}", "accession": acc, "ticker": ticker, "fiscal_year": fy,
                            "section": c["section"], "seq": c["seq"], "text": c["text"],
                            "content_hash": hashlib.md5(c["text"].encode()).hexdigest()} for c in pieces])
        con.execute("BEGIN TRANSACTION")
        try:
            con.execute("DELETE FROM chunks WHERE accession = ?", [acc])
            new += _insert_ignore(con, "chunks", df)
            con.execute("UPDATE filings SET chunker_version = ? WHERE accession = ?", [CHUNKER_VERSION, acc])
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise
    return {"chunks": new, "filings_chunked": len(todo)}


def ingest(con, client, tickers=None):
    tickers = list(tickers or BANKS)
    init_schema(con)
    out = {}
    out.update(load_filings(con, client, tickers))
    out.update(load_facts(con, client, tickers))
    out.update(load_chunks(con, client))
    return out
