import duckdb

from tenk.metrics import SERVING_TABLES, export_snapshot, serving_from_snapshot


def metric(con, name):
    return con.execute("SELECT fiscal_year, value, source_concept, accession FROM metrics_annual "
                       "WHERE ticker = 'JPM' AND metric = ? ORDER BY fiscal_year", [name]).fetchall()


def test_later_filing_restates_earlier_year(warehouse):
    assert metric(warehouse, "net_income")[0] == (2023, 41e9, "NetIncomeLoss", "0000019617-25-000270")


def test_only_full_year_10k_values(warehouse):
    # the Q4-only (3 month) value in the 10-K and the 10-Q values are ignored
    assert [(y, v) for y, v, _, _ in metric(warehouse, "net_income")] == [(2023, 41e9), (2024, 50e9)]
    assert [(y, v) for y, v, _, _ in metric(warehouse, "total_assets")] == [(2023, 3.8e12), (2024, 4.0e12)]


def test_concept_priority_with_fallback(warehouse):
    assert [(y, c) for y, _, c, _ in metric(warehouse, "total_revenue")] == [
        (2023, "Revenues"), (2024, "RevenuesNetOfInterestExpense")]


def test_serving_db_holds_only_curated_tables(serving_path):
    with duckdb.connect(str(serving_path), read_only=True) as con:
        tables = {r[0] for r in con.execute("SELECT table_name FROM information_schema.tables").fetchall()}
    assert tables == set(SERVING_TABLES)                  # raw facts never reach the agent


def test_snapshot_round_trip_is_identical(serving_path, tmp_path):
    export_snapshot(serving_path, tmp_path / "snap")
    rebuilt = tmp_path / "rebuilt.duckdb"
    serving_from_snapshot(tmp_path / "snap", rebuilt)
    with duckdb.connect(str(serving_path), read_only=True) as a, duckdb.connect(str(rebuilt), read_only=True) as b:
        for table in SERVING_TABLES:
            assert a.execute(f"SELECT * FROM {table}").fetchall() == b.execute(f"SELECT * FROM {table}").fetchall()
