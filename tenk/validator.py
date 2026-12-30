"""SQL guard rail for the agent (from ai-data-foundations Week 10), including the fix for the bypass found there.

Week 10 finding: subtracting CTE names from table names let `WITH emp_sal AS (SELECT * FROM emp_sal) ...` read the
real table, because the inner `emp_sal` was mistaken for the CTE. Here a reference only counts as a CTE when it is
not inside that CTE's own definition (and schema-qualified names are always real tables).
This is a guard rail that gives the model clear errors; the read-only serving database is the real boundary.
"""
import sqlglot
from sqlglot import exp

WRITE_NODES = (exp.Insert, exp.Update, exp.Delete, exp.Drop, exp.Create)


def real_tables(tree):
    cte_names = {c.alias_or_name for c in tree.find_all(exp.CTE)}
    tables = set()
    for t in tree.find_all(exp.Table):
        name = t.name or t.sql()                       # table functions like read_csv(...) have no name
        if t.db or t.catalog:
            tables.add(name)                           # main.x / db.main.x always means a real table
            continue
        enclosing = t.find_ancestor(exp.CTE)
        self_reference = enclosing is not None and enclosing.alias_or_name == t.name
        if t.name in cte_names and not self_reference:
            continue                                   # a reference to a CTE defined in this query
        tables.add(name)
    return tables


def validate_sql(sql, allowed_tables, max_rows=50):
    # pattern: parse to a syntax tree, then guard checks in order, returning early on the first failure
    # time: O(n), space: O(n)   (n = nodes in the parsed tree)
    try:
        stmts = sqlglot.parse(sql or "", read="duckdb")
    except sqlglot.errors.SqlglotError as e:
        return (False, f"parse error: {str(e).splitlines()[0][:150]}", None)
    cleaned = [x for x in stmts if x is not None]
    if len(cleaned) == 0:
        return (False, "empty", None)
    if len(cleaned) > 1:
        return (False, "multiple statements", None)
    tree = cleaned[0]
    if any(tree.find_all(*WRITE_NODES)):
        return (False, "write operation", None)
    if not isinstance(tree, exp.Query):
        return (False, "not a SELECT", None)
    for t in sorted(real_tables(tree)):
        if t not in allowed_tables:
            return (False, f"table not allowed: {t}", None)
    limit = tree.args.get("limit")
    value = limit.expression if limit is not None else None
    if value is not None and value.is_int and int(value.name) <= max_rows:
        return (True, "ok", tree.sql(dialect="duckdb"))
    return (True, "ok", tree.limit(max_rows).sql(dialect="duckdb"))     # add or cap the LIMIT (keeps any OFFSET)
