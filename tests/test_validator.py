import pytest

from tenk.validator import validate_sql

ALLOWED = {"metrics_annual", "companies", "metric_definitions"}


@pytest.mark.parametrize("sql, expected_sql", [
    ("SELECT value FROM metrics_annual WHERE ticker = 'JPM'", "SELECT value FROM metrics_annual WHERE ticker = 'JPM' LIMIT 50"),
    ("SELECT * FROM companies LIMIT 5", "SELECT * FROM companies LIMIT 5"),
    ("SELECT * FROM metrics_annual LIMIT 100000", "SELECT * FROM metrics_annual LIMIT 50"),
    ("WITH t AS (SELECT * FROM metrics_annual) SELECT * FROM t", "WITH t AS (SELECT * FROM metrics_annual) SELECT * FROM t LIMIT 50"),
])
def test_allowed_queries_get_a_row_cap(sql, expected_sql):
    assert validate_sql(sql, ALLOWED) == (True, "ok", expected_sql)


@pytest.mark.parametrize("sql, reason", [
    ("WITH chunks AS (SELECT * FROM chunks) SELECT * FROM chunks", "table not allowed: chunks"),   # CTE shadowing
    ("SELECT * FROM main.chunks", "table not allowed: chunks"),
    ("SELECT * FROM read_csv('/etc/passwd')", "table not allowed"),
    ("DELETE FROM metrics_annual", "write operation"),
    ("DROP TABLE companies", "write operation"),
    ("SELECT 1; DROP TABLE companies", "multiple statements"),
    ("COPY metrics_annual TO 'out.csv'", "not a SELECT"),
    ("", "empty"),
])
def test_rejected_queries(sql, reason):
    ok, why, safe = validate_sql(sql, ALLOWED)
    assert not ok and why.startswith(reason) and safe is None
