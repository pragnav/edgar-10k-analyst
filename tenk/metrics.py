"""Curated layer: one trustworthy value per (bank, metric, fiscal year) from messy XBRL, plus the serving DB.

XBRL facts repeat: each 10-K re-reports prior years as comparatives, banks tag the same idea with different
concepts (GS/MS: RevenuesNetOfInterestExpense, BAC/C: Revenues), and SEC's de-duplicating `frame` tag is often
missing for the newest filing. So: filter to annual 10-K facts of the right shape, then keep the
highest-priority concept and, within it, the most recently filed value (a later restatement wins).
"""
from pathlib import Path

import duckdb

# metric -> (concepts in priority order, kind, unit, description). This is the semantic layer the agent sees.
METRICS = {
    "net_income": (["NetIncomeLoss"], "duration", "USD",
                   "Net income attributable to the company for the fiscal year."),
    "total_revenue": (["RevenuesNetOfInterestExpense", "Revenues"], "duration", "USD",
                      "Total net revenue (revenue net of interest expense) for the fiscal year."),
    "net_interest_income": (["InterestIncomeExpenseNet"], "duration", "USD",
                            "Interest income minus interest expense for the fiscal year."),
    "noninterest_income": (["NoninterestIncome"], "duration", "USD",
                           "Fees, trading and other income that is not interest, for the fiscal year."),
    "noninterest_expense": (["NoninterestExpense"], "duration", "USD",
                            "Operating expenses (compensation, occupancy, technology, ...) for the fiscal year."),
    "provision_for_credit_losses": (["ProvisionForLoanLeaseAndOtherLosses", "ProvisionForLoanLossesExpensed",
                                     "ProvisionForLoanAndLeaseLosses", "ProvisionForCreditLosses"], "duration", "USD",
                                    "Expense set aside for expected credit (loan) losses in the fiscal year; "
                                    "a negative value is a net benefit (reserve release)."),
    "eps_diluted": (["EarningsPerShareDiluted"], "duration", "USD/shares",
                    "Diluted earnings per common share for the fiscal year, in dollars per share."),
    "dividends_per_share": (["CommonStockDividendsPerShareDeclared", "CommonStockDividendsPerShareCashPaid"],
                            "duration", "USD/shares",
                            "Common dividends per share for the fiscal year, in dollars per share (declared; falls back "
                            "to cash paid when a bank only tags quarterly declared amounts - see source_concept)."),
    "total_assets": (["Assets"], "instant", "USD", "Total assets at fiscal year end (December 31)."),
    "total_deposits": (["Deposits"], "instant", "USD", "Total deposits at fiscal year end (December 31)."),
    "stockholders_equity": (["StockholdersEquity"], "instant", "USD",
                            "Total stockholders' equity at fiscal year end (December 31)."),
    "net_loans": (["FinancingReceivableExcludingAccruedInterestAfterAllowanceForCreditLoss"], "instant", "USD",
                  "Loans net of the allowance for credit losses at fiscal year end (December 31)."),
}

BUILD_METRICS_SQL = """
CREATE OR REPLACE TABLE metrics_annual AS
WITH cand AS (
    SELECT f.ticker, d.metric, year(f.period_end) AS fiscal_year, f.value, f.unit, f.concept AS source_concept,
           f.accession, f.filed, d.priority
    FROM facts f
    JOIN metric_concepts d ON f.concept = d.concept AND f.unit = d.unit
    WHERE f.form IN ('10-K', '10-K/A')
      AND (   (d.kind = 'duration' AND f.period_start IS NOT NULL
               AND date_diff('day', f.period_start, f.period_end) BETWEEN 350 AND 380)
           OR (d.kind = 'instant' AND f.period_start IS NULL
               AND month(f.period_end) = 12 AND day(f.period_end) = 31))
)
SELECT c.ticker, co.name AS company, c.metric, c.fiscal_year, c.value, c.unit, c.source_concept, c.accession, c.filed
FROM cand c JOIN companies co USING (ticker)
QUALIFY row_number() OVER (PARTITION BY c.ticker, c.metric, c.fiscal_year
                           ORDER BY c.priority, c.filed DESC, c.accession DESC) = 1
"""


def build_metrics(con):
    con.execute("CREATE OR REPLACE TABLE metric_concepts (metric VARCHAR, concept VARCHAR, priority INTEGER, "
                "kind VARCHAR, unit VARCHAR)")
    con.execute("CREATE OR REPLACE TABLE metric_definitions (metric VARCHAR, kind VARCHAR, unit VARCHAR, "
                "description VARCHAR)")
    for metric, (concepts, kind, unit, desc) in METRICS.items():
        con.execute("INSERT INTO metric_definitions VALUES (?, ?, ?, ?)", [metric, kind, unit, desc])
        for priority, concept in enumerate(concepts):
            con.execute("INSERT INTO metric_concepts VALUES (?, ?, ?, ?, ?)", [metric, concept, priority, kind, unit])
    con.execute(BUILD_METRICS_SQL)
    return con.execute("SELECT COUNT(*) FROM metrics_annual").fetchall()[0][0]


SERVING_TABLES = {   # what the agent can see, nothing else; sorted so every rebuild stores rows in the same order
    "companies": "SELECT ticker, cik, name FROM companies ORDER BY ticker",
    "metric_definitions": "SELECT * FROM metric_definitions ORDER BY metric",
    "metrics_annual": "SELECT * FROM metrics_annual ORDER BY ticker, metric, fiscal_year",
    "filings": "SELECT accession, ticker, fiscal_year, filing_date, url FROM filings ORDER BY accession",
    "chunks": "SELECT chunk_id, accession, ticker, fiscal_year, section, seq, text FROM chunks ORDER BY chunk_id",
}


def _counts(serving_path):
    with duckdb.connect(str(serving_path), read_only=True) as check:
        return {t: check.execute(f"SELECT COUNT(*) FROM {t}").fetchall()[0][0] for t in SERVING_TABLES}


def build_serving(con, serving_path: Path):
    """Write the curated tables to a separate database file that the agent opens read-only."""
    serving_path = Path(serving_path)
    if serving_path.exists():
        serving_path.unlink()
    con.execute(f"ATTACH '{serving_path.as_posix()}' AS serving")
    try:
        for table, query in SERVING_TABLES.items():
            con.execute(f"CREATE TABLE serving.{table} AS {query}")
    finally:
        con.execute("DETACH serving")
    return _counts(serving_path)


def export_snapshot(serving_path: Path, snapshot_dir: Path):
    """Parquet copy of the serving tables (open format, small): committed so anyone can rebuild the exact data."""
    snapshot_dir = Path(snapshot_dir)
    snapshot_dir.mkdir(parents=True, exist_ok=True)
    with duckdb.connect(str(serving_path), read_only=True) as con:
        for table in SERVING_TABLES:
            target = (snapshot_dir / f"{table}.parquet").as_posix()
            con.execute(f"COPY (SELECT * FROM {table}) TO '{target}' (FORMAT parquet, COMPRESSION zstd)")
    return sorted(p.name for p in snapshot_dir.glob("*.parquet"))


def serving_from_snapshot(snapshot_dir: Path, serving_path: Path):
    """Rebuild serving.duckdb from the Parquet snapshot: no SEC download needed."""
    serving_path = Path(serving_path)
    serving_path.parent.mkdir(parents=True, exist_ok=True)
    if serving_path.exists():
        serving_path.unlink()
    with duckdb.connect(str(serving_path)) as con:
        for table in SERVING_TABLES:
            source = (Path(snapshot_dir) / f"{table}.parquet").as_posix()
            con.execute(f"CREATE TABLE {table} AS SELECT * FROM read_parquet('{source}')")
    return _counts(serving_path)
