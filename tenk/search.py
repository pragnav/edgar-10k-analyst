"""Keyword (BM25) search over 10-K chunks, with exact ticker / section filtering.

Every chunk is scored, then filtered, then the top k are taken: that is an exact pre-filter (no ANN), so a
filter on one bank never under-fills results the way post-filtering an approximate index does.
"""
import re

import numpy as np
from rank_bm25 import BM25Okapi

TOKEN = re.compile(r"[a-z0-9]+(?:['.-][a-z0-9]+)*")
STOPWORDS = set("""a an and are as at be by for from has have in is it its of on or that the this to was were will with
which their our we they these those such than other also may can could would""".split())


def tokenize(text):
    return [t for t in TOKEN.findall(text.lower()) if t not in STOPWORDS]


class ChunkSearch:
    def __init__(self, rows):
        """rows: dicts with chunk_id, ticker, fiscal_year, section, text."""
        self.rows = rows
        self.bm25 = BM25Okapi([tokenize(r["text"]) for r in rows]) if rows else None

    @classmethod
    def from_connection(cls, con):
        cols = ["chunk_id", "ticker", "fiscal_year", "section", "text"]
        data = con.execute(f"SELECT {', '.join(cols)} FROM chunks ORDER BY chunk_id").fetchall()
        return cls([dict(zip(cols, r)) for r in data])

    def search(self, query, ticker=None, section=None, k=5):
        if not self.bm25:
            return []
        scores = self.bm25.get_scores(tokenize(query))
        out = []
        for i in np.argsort(-scores, kind="stable"):          # stable: tied scores keep chunk_id order everywhere
            if scores[i] <= 0 or len(out) == k:
                break
            row = self.rows[i]
            if (ticker and row["ticker"] != ticker) or (section and row["section"] != section):
                continue
            out.append({**row, "score": round(float(scores[i]), 3)})
        return out
