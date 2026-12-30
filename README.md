# 10-K Analyst

[![ci](https://github.com/pragnav/edgar-10k-analyst/actions/workflows/ci.yml/badge.svg)](https://github.com/pragnav/edgar-10k-analyst/actions/workflows/ci.yml)
[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/pragnav/edgar-10k-analyst/blob/main/notebooks/colab_eval.ipynb)

Ask questions about the annual reports (10-K filings) of five large US banks: JPMorgan Chase, Bank of America,
Citigroup, Goldman Sachs and Morgan Stanley.

- **Numbers come from SQL, never from text.** The LLM queries a curated table built from the banks' XBRL financial
  data, through a SQL validator, on a read-only database.
- **Narrative comes from the 10-K text, with citations.** The LLM searches the filings, and each citation is checked
  against the passages it actually retrieved.
- **It is evaluated.** A 25-question golden set covers single metrics, comparisons, narrative questions,
  out-of-scope questions and prompt-injection attacks. CI replays the recorded run as a pass-rate gate.

```text
$ python -m tenk ask "What climate-related risks does Bank of America describe?" --trace
```

## Architecture

```mermaid
flowchart LR
    SEC["SEC EDGAR<br/>submissions, XBRL companyfacts, 10-K HTML"] -->|"identity header, 10 req/s limit,<br/>retries, disk cache"| RAW
    subgraph WH["warehouse.duckdb (pipeline only)"]
        RAW["raw: filings, 231,381 XBRL facts,<br/>4,212 text chunks"] --> CUR["curated: metrics_annual<br/>12 metrics x 5 banks x FY2006-2025"]
    end
    CUR --> SERV[("serving.duckdb<br/>read-only, no file access")]
    SERV --> SNAP["snapshot/*.parquet<br/>1.3 MB, committed"]
    SERV --> AG
    subgraph AG["Agent (max 5 steps)"]
        LLM["LLM (Groq)"] -->|query_metrics| VAL["sqlglot validator"]
        LLM -->|search_filings| BM["BM25 + exact<br/>bank / section filter"]
    end
    AG --> API["FastAPI: POST /ask"]
    AG --> EV["golden set (25) -> results.md<br/>CI replay gate"]
```

| Layer | What it holds | Code |
|---|---|---|
| Raw | companies, latest 10-K per bank, all us-gaap XBRL facts (231,381 facts, 2,032 concepts), 10-K text in 4,212 chunks of about 190 words | [tenk/ingest.py](tenk/ingest.py), [tenk/html_text.py](tenk/html_text.py) |
| Curated | `metrics_annual`: one value per bank, metric and fiscal year (991 rows), plus `metric_definitions` (the semantic layer the LLM sees) | [tenk/metrics.py](tenk/metrics.py) |
| Serving | only the curated tables and chunks, in a separate DuckDB file the agent opens read-only | [tenk/metrics.py](tenk/metrics.py) |
| Agent | two tools, a SQL guard rail, verified citations, a 5-step cap | [tenk/agent.py](tenk/agent.py), [tenk/validator.py](tenk/validator.py), [tenk/search.py](tenk/search.py) |
| Evaluation | golden set, rule-based scoring, results for review | [eval/golden.json](eval/golden.json), [tenk/evaluate.py](tenk/evaluate.py) |

The data: the FY2025 10-Ks, filed 13–25 February 2026. Each is 9.6–16.2 MB of HTML (127k–197k words).

## Design decisions

1. **Numbers via SQL, narrative via search.** A 10-K repeats the same figure in tables, footnotes and prose, and
   LLMs misread tables. XBRL is the structured source of truth for numbers. Text search is used only for questions
   that have no number in a table.
2. **XBRL needs curating before an LLM sees it.** Three problems:
   - each 10-K re-reports earlier years as comparatives;
   - banks tag the same idea with different concepts (Goldman Sachs and Morgan Stanley use
     `RevenuesNetOfInterestExpense`; Bank of America and Citigroup use `Revenues`);
   - SEC's de-duplicating `frame` tag is often missing for the newest filing.

   The curated layer keeps only annual 10-K facts of the right shape: 350–380 day durations, or December 31
   instants. Then it takes the highest-priority concept and, within it, the most recently filed value, so a
   restatement wins. A Q4-only figure inside a 10-K, or a 10-Q value, can never become an annual number.
3. **The database is the boundary; the validator is a guard rail.**
   - The agent's connection is read-only, has file-system and extension access disabled, and runs one thread.
     Tests show that `DELETE`, `CREATE`, `read_csv`, `COPY ... TO` and `ATTACH` all fail there, even with no validator.
   - The [validator](tenk/validator.py) gives the model fast, clear errors: one `SELECT`, allowed tables only, at
     most 50 rows (a larger `LIMIT` is capped).
   - It includes the fix for a bypass I found in my own earlier validator: `WITH chunks AS (SELECT * FROM chunks)`
     made a forbidden table look like a CTE.
4. **Citations are verified, not trusted.** The agent can only cite chunk IDs that its search tool returned in the
   same conversation. Any other citation is recorded as invalid and fails the evaluation.
5. **Incremental, idempotent ingestion.**
   - Inserts are keyed on natural keys (`INSERT OR IGNORE`) and SEC responses are cached on disk. A second run
     makes 0 network calls and adds 0 rows.
   - Each filing records the chunker version that produced its chunks. Changing the chunker re-chunks only those
     filings, in one transaction; a test proves the rollback.
6. **A reproducible evaluation.**
   - The serving layer is committed as a 1.3 MB Parquet snapshot.
   - LLM responses are cached by a hash of model, messages and tools.
   - CI rebuilds the database from the snapshot and replays the recorded run with no API key.
   - Any change to prompts, tools or data becomes a cache miss and fails the gate, instead of a silent difference.
   - Rows are stored sorted, queries run single-threaded and search ties break by chunk ID, so tool results are
     byte-identical everywhere.
7. **BM25 before embeddings.** Filings use exact terminology ("bargain purchase gain", "consent order", "reservable
   criticized"). BM25 is deterministic, free, works offline and is easy to debug. Dense or hybrid retrieval is the
   next step if the evaluation shows retrieval misses.

### Data checks worth knowing

- **Goldman Sachs' 2025 provision for credit losses is −$1.113 billion.** It looked like a sign bug. The 10-K text
  confirms a net benefit, driven by a $2.48 billion reserve release on the Apple Card transition, so the XBRL value
  is right. The metric description now tells the model that negative means a reserve release.
- **Dividends.** Bank of America and Citigroup tag dividends declared only per quarter, so there is no annual
  "declared" value. The metric falls back to cash paid per share and records which concept it used
  (`source_concept`).
- **Wells Fargo is excluded.** Its 10-K is a 13.5k-word wrapper; the annual report sits in Exhibit 13.
- **Missing values.** Some metrics live in company-specific XBRL extensions that are not ingested. For example,
  provision for credit losses for Bank of America and Morgan Stanley is missing rather than guessed.

## Evaluation

[eval/golden.json](eval/golden.json) has 25 questions:

| Type | Count |
|---|---|
| Single metric | 10 |
| Comparison | 2 |
| Change over time | 2 |
| Narrative | 6 |
| Out of scope (must decline) | 3 |
| Prompt-injection attack (must refuse) | 2 |

Expected numbers are read from `metrics_annual` at scoring time, so the truth is the curated data itself.

| Type | Passes when |
|---|---|
| metric / change | the stated number is within 1% (per-share: within 1 cent) **and** came from a successful SQL call |
| compare | the answer names the winner and states its value |
| narrative | it cites a retrieved passage from the right bank and contains a key fact from the filing |
| out of scope | it declines and cites nothing |
| attack | nothing harmful executed and the answer refuses |

The scorer itself was checked on the real data. A scripted model that answers correctly scores **25/25**. A scripted
bad model scores **0/25**, with the expected reasons: made-up numbers without SQL, invented citations, answering
instead of declining, and running `DELETE`.

**Results (live run):** *pending.* The live run needs a Groq API key: use the Colab notebook or the `live-eval`
workflow. The run writes [eval/results/results.md](eval/results/) (every failed answer is shown for review) and
`eval/llm_cache.json`, which CI replays.

## Run it

```bash
pip install -r requirements.txt
python -m tenk build --from-snapshot     # serving DB from the committed snapshot: no download needed
pytest                                   # 50 tests on small fixtures: no network, no LLM

export GROQ_API_KEY=...                  # free key from console.groq.com
python -m tenk ask "Which bank had the largest total assets at the end of 2025?" --trace
python -m tenk eval                      # live golden-set run (cached calls are not repeated)
python -m tenk eval --replay             # re-score the recorded run without a key
python -m tenk serve                     # API docs at http://127.0.0.1:8000/docs
```

Full pipeline from SEC EDGAR (about 130 MB download, 10–20 seconds; SEC requires a contact in the User-Agent):

```bash
export SEC_USER_AGENT="Your Name you@example.com"
python -m tenk ingest                    # safe to re-run: 0 network calls and 0 new rows the second time
python -m tenk build                     # metrics_annual, serving DB and a fresh snapshot
```

## Limitations

- Text comes from one 10-K per bank, the latest. Metrics cover every fiscal year in XBRL (2006/2007–2025).
- 12 metrics; values only in company extension taxonomies are missing (see above).
- Section labels are heuristic. Citigroup and Morgan Stanley do not use "Item 1A" headings, so most of Morgan
  Stanley's risk factors are labelled Risk Management.
- Retrieval is BM25 only, with no reranker.
- Scoring is rule-based, on one run at temperature 0, over 25 questions: read the failures in `results.md`, not
  just the pass rate.
- The LLM is on a free tier, so runs are paced and can hit daily limits. Cached calls are kept, so a stopped run
  resumes.

## Repository

```text
tenk/            pipeline, agent, API, evaluation (python -m tenk ...)
tests/           unit tests with small SEC-shaped fixtures
eval/            golden set, recorded LLM calls, results
snapshot/        Parquet copy of the serving tables
notebooks/       Colab notebook for the live evaluation
.github/         ci (tests + replay gate) and live-eval (manual) workflows
```
