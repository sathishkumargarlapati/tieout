"""The BigQuery dialect: the same checks, written in GoogleSQL.

No BigQuery project is used. Each check is parsed as BigQuery SQL with sqlglot, then
translated by sqlglot into DuckDB, run on synthetic data, and compared with the DuckDB
check, which the rest of the test suite verifies. sqlglot reproduces BigQuery's own
behavior where the two differ (for example, BigQuery's LEAST returns NULL when any
argument is NULL), so a difference in meaning shows up as a difference in results.
The formulas and data are the ones the Snowflake tests use. All data is synthetic.
"""

from __future__ import annotations

import re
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


def _bigquery_to_duckdb(sql: str) -> str:
    parsed = sqlglot.parse_one(sql, read="bigquery")
    return parsed.sql(dialect="duckdb")


def _results(con, sql: str) -> list[tuple]:
    return con.execute(sql).fetchall()


@pytest.mark.parametrize("formula", FORMULAS)
def test_bigquery_check_finds_what_the_duckdb_check_finds(con, formula: str) -> None:
    load_rows(con, ROWS, report_date="2026-06-30")
    edit = Edit("T-1", "validity", formula)
    duck = compile_edit(edit)
    bq = compile_edit(edit, dialect="bigquery")
    assert _results(con, _bigquery_to_duckdb(bq.sql)) == _results(con, duck.sql)
    summary = _results(con, _bigquery_to_duckdb(bq.summary_sql))
    assert summary == _results(con, duck.summary_sql)


def test_the_comparison_finds_something() -> None:
    """Guard against a comparison that passes only because both checks found nothing."""
    import duckdb

    con = duckdb.connect()
    load_rows(con, ROWS, report_date="2026-06-30")
    statuses: set[str] = set()
    for formula in FORMULAS:
        sql = compile_edit(Edit("T-1", "validity", formula), dialect="bigquery").sql
        statuses.update(row[4] for row in con.execute(_bigquery_to_duckdb(sql)).fetchall())
    assert statuses == {"fail", "error"}


def test_an_unreadable_number_inside_min_or_max_is_an_error_in_bigquery(con) -> None:
    """BigQuery's LEAST and GREATEST return NULL when any argument is NULL; DuckDB's skip it."""
    load_rows(con, ROWS, report_date="2026-06-30")
    edit = Edit("T-1", "validity", "Max(cc:RCON2160[P0], cc:RCON0081[P0]) <= cc:RCON2170[P0]")
    bq = _results(con, _bigquery_to_duckdb(compile_edit(edit, dialect="bigquery").sql))
    assert [(row[2], row[4]) for row in bq] == [(2, "fail"), (3, "error")]


def test_a_division_by_zero_is_an_error_in_bigquery(con) -> None:
    """BigQuery stops a query that divides by zero, so the check divides by NULLIF(x, 0)."""
    rows = [(1, "2026-06-30", "RCON2170", 10), (1, "2026-06-30", "RCON2160", 0)]
    rows += [(2, "2026-06-30", "RCON2170", 10), (2, "2026-06-30", "RCON2160", 20)]
    load_rows(con, rows)
    edit = Edit("T-1", "validity", "cc:RCON2170[P0] / cc:RCON2160[P0] > 1")
    bq = compile_edit(edit, dialect="bigquery").sql
    assert "/ NULLIF(" in bq
    assert [(row[2], row[4]) for row in _results(con, _bigquery_to_duckdb(bq))] == [
        (1, "error"),
        (2, "fail"),
    ]


def test_the_square_root_of_a_negative_number_is_an_error_in_bigquery(con) -> None:
    """BigQuery stops a query that takes the square root of a negative number.

    The check takes the square root only of a number that is not negative, so the
    institution gets status error and the others are still checked.
    """
    rows = [(1, "2026-06-30", "RCON2160", -4), (2, "2026-06-30", "RCON2160", 9)]
    load_rows(con, rows)
    edit = Edit("T-1", "validity", "Sqrt(cc:RCON2160[P0]) = 2")
    bq = compile_edit(edit, dialect="bigquery").sql
    assert "THEN sqrt(" in bq
    assert [(row[2], row[4]) for row in _results(con, _bigquery_to_duckdb(bq))] == [
        (1, "error"),
        (2, "fail"),
    ]


def test_bigquery_sql_uses_only_bigquery_syntax() -> None:
    edits = read_edits_csv(ROOT / "examples" / "edits.csv")
    result = compile_edits(
        [*edits, *(Edit(f"T-{n}", "validity", f) for n, f in enumerate(FORMULAS))],
        dialect="bigquery",
    )
    assert result.dialect == "bigquery"
    for check in result.checks:
        for sql in (check.sql, check.summary_sql):
            sqlglot.parse_one(sql, read="bigquery")  # raises on a syntax error
            for other in ("FILTER (", "IS NOT TRUE", "TRY_CAST", "VARCHAR", "DOUBLE", "concat_ws"):
                assert other not in sql
            assert '"' not in sql  # BigQuery quotes identifiers with backticks
            assert " - INTERVAL" not in sql  # date - INTERVAL gives a DATETIME in BigQuery


def test_bigquery_column_names_are_plain() -> None:
    """BigQuery column names cannot contain @, /, [ or ], so items get plain names."""
    edit = Edit("T-1", "validity", "cc:RCON2170[P0] >= cc:RCON2170[-P1Y/-06-end]")
    sql = compile_edit(edit, dialect="bigquery").sql
    names = set(re.findall(r"`([^`]*)`", sql))
    assert names == {"RCON2170_P0", "RCON2170_P1Y_06_end"}
    # The values shown for a failure still use the official notation.
    assert "'RCON2170@P0=' ||" in sql


def test_two_names_that_look_alike_get_different_bigquery_names() -> None:
    edit = Edit("T-1", "validity", "cc:RCON2170[P0] >= 0")
    builder = _CheckBuilder(edit, parse(edit.expression), None, None, "bigquery")
    assert builder._ident("RCON2170@-P1Q") == "`RCON2170_P1Q`"
    assert builder._ident("RCON2170@P1Q") == "`RCON2170_P1Q_2`"
    assert builder._ident("RCON2170@-P1Q") == "`RCON2170_P1Q`"
    assert builder._ident("1@P0") == "`_1_P0`"


def test_quotes_and_backslashes_in_bigquery_text(con) -> None:
    """In BigQuery a backslash starts an escape, and '' does not stand for a quote."""
    load_rows(con, [(1, "2026-06-30", "TEXT4087", "Main \\ North")])
    edit = Edit("T-'1'", "validity", "cc:TEXT4087[P0] = 'Main \\ South'")
    bq = compile_edit(edit, dialect="bigquery").sql
    assert "'T-\\'1\\'' AS edit_id" in bq
    assert "'Main \\\\ South'" in bq
    duck = _results(con, compile_edit(edit).sql)
    assert duck and _results(con, _bigquery_to_duckdb(bq)) == duck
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
def test_period_dates_in_bigquery(con, written: str, reads: date) -> None:
    period = parse_period(written)
    assert period is not None
    sql = _period_date_sql(period, "DATE '2026-12-31'", "bigquery")
    assert con.execute(_bigquery_to_duckdb(f"SELECT {sql}")).fetchone()[0] == reads


def test_cli_compiles_for_bigquery(tmp_path: Path) -> None:
    out = tmp_path / "checks.sql"
    edits = str(ROOT / "examples" / "edits.csv")
    assert main(["compile", edits, "--dialect", "bigquery", "--out", str(out)]) == 0
    script = out.read_text(encoding="utf-8")
    assert script.startswith("-- TieOut ") and "edit checks for BigQuery" in script.splitlines()[0]
    assert "DATE_ADD(p.report_date, INTERVAL -3 MONTH)" in script


def test_sql_in_the_bigquery_guide_is_bigquery_sql() -> None:
    guide = (ROOT / "docs" / "bigquery.md").read_text(encoding="utf-8")
    blocks = re.findall(r"```sql\n(.*?)```", guide, re.DOTALL)
    assert blocks
    for block in blocks:
        for statement in sqlglot.parse(block, read="bigquery"):
            assert statement is not None
