"""The Databricks dialect: the same checks, written in Databricks SQL.

No Databricks workspace is used. Each check is parsed as Databricks SQL with sqlglot,
then translated by sqlglot into DuckDB, run on synthetic data, and compared with the
DuckDB check, which the rest of the test suite verifies. The formulas and data are the
ones the Snowflake tests use. All data is synthetic.

Databricks SQL is built on Apache Spark SQL. When PySpark is installed (it is not a
TieOut dependency), the last tests also run every check on a local Spark session with
ANSI mode on, as in Databricks SQL warehouses, and compare its rows with DuckDB's.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest
import sqlglot

from tieout import Edit, compile_edit, compile_edits, read_edits_csv
from tieout.cli import main
from tieout.compiler import _CheckBuilder, _period_date_sql
from tieout.expr import parse, parse_period

from .conftest import load_rows
from .test_snowflake import FORMULAS, ROWS

ROOT = Path(__file__).resolve().parents[1]


def _databricks_to_duckdb(sql: str) -> str:
    parsed = sqlglot.parse_one(sql, read="databricks")
    return parsed.sql(dialect="duckdb")


def _results(con, sql: str) -> list[tuple]:
    return con.execute(sql).fetchall()


@pytest.mark.parametrize("formula", FORMULAS)
def test_databricks_check_finds_what_the_duckdb_check_finds(con, formula: str) -> None:
    load_rows(con, ROWS, report_date="2026-06-30")
    edit = Edit("T-1", "validity", formula)
    duck = compile_edit(edit)
    dbx = compile_edit(edit, dialect="databricks")
    assert _results(con, _databricks_to_duckdb(dbx.sql)) == _results(con, duck.sql)
    summary = _results(con, _databricks_to_duckdb(dbx.summary_sql))
    assert summary == _results(con, duck.summary_sql)


def test_the_comparison_finds_something() -> None:
    """Guard against a comparison that passes only because both checks found nothing."""
    import duckdb

    con = duckdb.connect()
    load_rows(con, ROWS, report_date="2026-06-30")
    statuses: set[str] = set()
    for formula in FORMULAS:
        sql = compile_edit(Edit("T-1", "validity", formula), dialect="databricks").sql
        statuses.update(row[4] for row in con.execute(_databricks_to_duckdb(sql)).fetchall())
    assert statuses == {"fail", "error"}


def test_a_division_by_zero_is_an_error_in_databricks(con) -> None:
    """With ANSI mode on, Databricks stops a query that divides by zero.

    The check divides by NULLIF(x, 0), so the institution gets status error and the
    others are still checked.
    """
    rows = [(1, "2026-06-30", "RCON2170", 10), (1, "2026-06-30", "RCON2160", 0)]
    rows += [(2, "2026-06-30", "RCON2170", 10), (2, "2026-06-30", "RCON2160", 20)]
    load_rows(con, rows)
    edit = Edit("T-1", "validity", "cc:RCON2170[P0] / cc:RCON2160[P0] > 1")
    dbx = compile_edit(edit, dialect="databricks").sql
    assert "/ NULLIF(" in dbx
    assert [(row[2], row[4]) for row in _results(con, _databricks_to_duckdb(dbx))] == [
        (1, "error"),
        (2, "fail"),
    ]


@pytest.mark.parametrize(
    ("formula", "values"),
    [
        ("Trunc(cc:RCON2160[P0]) = 0", [-2.7, 2.7, 0.5, -0.5, 3]),
        ("Truncate(cc:RCON2160[P0], 1) = 0", [-2.75, 2.75, 0.05, -1.25, 3]),
    ],
)
def test_trunc_cuts_toward_zero_in_databricks(con, formula: str, values: list) -> None:
    """Databricks' trunc works only on dates, so a number is cut with floor or ceil."""
    rows = [(n, "2026-06-30", "RCON2160", value) for n, value in enumerate(values, 1)]
    load_rows(con, rows)
    edit = Edit("T-1", "validity", formula)
    dbx = compile_edit(edit, dialect="databricks").sql
    assert "trunc(" not in dbx
    duck = _results(con, compile_edit(edit).sql)
    assert duck and _results(con, _databricks_to_duckdb(dbx)) == duck


def test_databricks_sql_uses_only_databricks_syntax() -> None:
    edits = read_edits_csv(ROOT / "examples" / "edits.csv")
    result = compile_edits(
        [*edits, *(Edit(f"T-{n}", "validity", f) for n, f in enumerate(FORMULAS))],
        dialect="databricks",
    )
    assert result.dialect == "databricks"
    for check in result.checks:
        for sql in (check.sql, check.summary_sql):
            sqlglot.parse_one(sql, read="databricks")  # raises on a syntax error
            for other in ("VARCHAR", "INTEGER", "INTERVAL", "trunc(", "FILTER ("):
                assert other not in sql
            assert '"' not in sql  # Databricks quotes identifiers with backticks


def test_databricks_column_names_keep_the_official_notation() -> None:
    """Databricks allows any character in a quoted name, so item names are unchanged."""
    edit = Edit("T-1", "validity", "cc:RCON2170[P0] >= cc:RCON2170[-P1Y/-06-end]")
    sql = compile_edit(edit, dialect="databricks").sql
    names = set(re.findall(r"`([^`]*)`", sql))
    assert names == {"RCON2170@P0", "RCON2170@-P1Y/06-end"}
    builder = _CheckBuilder(edit, parse(edit.expression), None, None, "databricks")
    assert builder._ident("a`b") == "`a``b`"


def test_quotes_and_backslashes_in_databricks_text(con) -> None:
    """In Databricks a backslash starts an escape, and 'O''Hare' would read as OHare."""
    load_rows(con, [(1, "2026-06-30", "TEXT4087", "Main \\ North")])
    edit = Edit("T-'1'", "validity", "cc:TEXT4087[P0] = 'Main \\ South'")
    dbx = compile_edit(edit, dialect="databricks").sql
    assert "'T-\\'1\\'' AS edit_id" in dbx
    assert "'Main \\\\ South'" in dbx
    duck = _results(con, compile_edit(edit).sql)
    assert duck and _results(con, _databricks_to_duckdb(dbx)) == duck
    assert duck[0][0] == "T-'1'"


@pytest.mark.parametrize(
    ("written", "reads"),
    [
        ("-P1Q", date(2026, 9, 30)),
        ("-P2Q", date(2026, 6, 30)),
        ("-P1Y", date(2025, 12, 31)),
        ("-P1M", date(2026, 11, 30)),
        ("-P1D", date(2026, 12, 30)),
        ("-P1Y/-06-end", date(2025, 6, 30)),
    ],
)
def test_period_dates_in_databricks(con, written: str, reads: date) -> None:
    period = parse_period(written)
    assert period is not None
    sql = _period_date_sql(period, "DATE '2026-12-31'", "databricks")
    assert con.execute(_databricks_to_duckdb(f"SELECT {sql}")).fetchone()[0] == reads


def test_cli_compiles_for_databricks(tmp_path: Path) -> None:
    out = tmp_path / "checks.sql"
    edits = str(ROOT / "examples" / "edits.csv")
    assert main(["compile", edits, "--dialect", "databricks", "--out", str(out)]) == 0
    script = out.read_text(encoding="utf-8")
    assert script.startswith("-- TieOut ")
    assert "edit checks for Databricks" in script.splitlines()[0]
    assert "add_months(p.report_date, -3)" in script


def test_sql_in_the_databricks_guide_is_databricks_sql() -> None:
    guide = (ROOT / "docs" / "databricks.md").read_text(encoding="utf-8")
    blocks = re.findall(r"```sql\n(.*?)```", guide, re.DOTALL)
    assert blocks
    for block in blocks:
        for statement in sqlglot.parse(block, read="databricks"):
            assert statement is not None


# -- On Apache Spark, when PySpark is installed ---------------------------------------


@pytest.fixture(scope="module")
def spark() -> Iterator[object]:
    pyspark_sql = pytest.importorskip("pyspark.sql")
    session = (
        pyspark_sql.SparkSession.builder.master("local[1]")
        .config("spark.ui.enabled", "false")
        .config("spark.sql.ansi.enabled", "true")
        .config("spark.sql.session.timeZone", "UTC")
        .getOrCreate()
    )
    session.sparkContext.setLogLevel("ERROR")
    rows = [
        (rssd_id, date.fromisoformat(when), mdrm, None if value is None else str(value))
        for rssd_id, when, mdrm, value in ROWS
    ]
    schema = "rssd_id BIGINT, report_date DATE, mdrm STRING, value STRING"
    session.createDataFrame(rows, schema).createOrReplaceTempView("tieout_items")
    session.sql(
        "CREATE OR REPLACE TEMP VIEW tieout_periods AS SELECT DISTINCT rssd_id, report_date "
        "FROM tieout_items WHERE report_date = DATE '2026-06-30'"
    )
    yield session
    session.stop()


@pytest.mark.parametrize("formula", FORMULAS)
def test_spark_finds_what_duckdb_finds(spark, con, formula: str) -> None:
    load_rows(con, ROWS, report_date="2026-06-30")
    edit = Edit("T-1", "validity", formula)
    duck = compile_edit(edit)
    dbx = compile_edit(edit, dialect="databricks")
    for spark_sql, duck_sql in ((dbx.sql, duck.sql), (dbx.summary_sql, duck.summary_sql)):
        on_spark = [tuple(row) for row in spark.sql(spark_sql).collect()]
        assert on_spark == _results(con, duck_sql)
