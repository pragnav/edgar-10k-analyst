from tenk.search import ChunkSearch

ROWS = [
    {"chunk_id": "a:00000", "ticker": "JPM", "fiscal_year": 2025, "section": "Cybersecurity",
     "text": "The Chief Information Security Officer leads cyber operations and incident response."},
    {"chunk_id": "a:00001", "ticker": "JPM", "fiscal_year": 2025, "section": "Risk Factors",
     "text": "Climate change brings physical risks and transition risks to the loan book."},
    {"chunk_id": "b:00000", "ticker": "BAC", "fiscal_year": 2025, "section": "Risk Factors",
     "text": "Climate risk includes extreme weather and transition risk for commercial clients."},
    {"chunk_id": "b:00001", "ticker": "BAC", "fiscal_year": 2025, "section": "MD&A",
     "text": "Net interest income rose because deposit costs fell."},
] + [  # filler, so query terms are rare enough to get a positive BM25 IDF (as in the real 4,000+ chunk corpus)
    {"chunk_id": f"f:{i:05d}", "ticker": "GS", "fiscal_year": 2025, "section": "Other",
     "text": f"Paragraph {i} about dividends, share repurchases and capital returns."} for i in range(6)
]


def ids(hits):
    return [h["chunk_id"] for h in hits]


def test_best_match_first():
    assert ids(ChunkSearch(ROWS).search("chief information security officer"))[0] == "a:00000"


def test_ticker_and_section_filters_are_exact():
    s = ChunkSearch(ROWS)
    assert ids(s.search("climate transition risk", ticker="BAC")) == ["b:00000"]
    assert set(ids(s.search("climate transition risk", section="Risk Factors"))) == {"a:00001", "b:00000"}
    assert s.search("climate transition risk", ticker="GS") == []


def test_no_match_and_empty_index():
    assert ChunkSearch(ROWS).search("zebra giraffe") == []
    assert ChunkSearch([]).search("anything") == []
