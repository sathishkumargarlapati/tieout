"""The dbt package: one dbt test per edit, reading two models in the user's project.

Most of these tests need no dbt: they render the few Jinja expressions TieOut writes and
run the SQL in DuckDB. When dbt-duckdb is installed (it is not a TieOut dependency), the
last test also runs the package in a real dbt project. All data is synthetic.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from importlib.util import find_spec
from pathlib import Path

import duckdb
import pytest
import sqlglot

from tieout import DbtPackageError, Edit, check, compile_edits, read_edits_csv, write_dbt_package
from tieout.cli import main
from tieout.compiler import DIALECTS

from .conftest import load_rows

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_EDITS = ROOT / "examples" / "edits.csv"
EXAMPLE_ITEMS = ROOT / "examples" / "items.csv"
HAS_ROWS = "tieout_data_has_rows_to_check"
ONE_VALUE = "tieout_data_has_one_value_per_item"


def _render(text: str) -> str:
    """What dbt makes of a test file: only the Jinja that TieOut writes is accepted."""
    text = re.sub(r"\A\{#.*?#\}\n\{\{ config\(.*?\) \}\}\n", "", text)
    text = re.sub(r"\{\{ ref\('(\w+)'\) \}\}", r"\1", text)
    parts = text.split("{{ '{' }}")
    assert not any(re.search(r"\{[{%#]", part) for part in parts)
    return "{".join(parts)


def _write(tmp_path: Path, edits: list[Edit], dialect: str = "duckdb") -> dict[str, str]:
    files = write_dbt_package(compile_edits(edits, dialect=dialect), tmp_path / "pkg")
    return {path.stem: path.read_text(encoding="utf-8") for path in files}


def test_the_tests_find_what_tieout_check_finds(tmp_path: Path) -> None:
    edits = read_edits_csv(EXAMPLE_EDITS)
    con = duckdb.connect()
    con.execute(f"CREATE TABLE tieout_items AS FROM read_csv('{EXAMPLE_ITEMS}', all_varchar=true)")
    con.execute("ALTER TABLE tieout_items ALTER report_date TYPE DATE")
    con.execute(
        "CREATE VIEW tieout_periods AS SELECT DISTINCT rssd_id, report_date FROM tieout_items"
    )
    found = [
        row
        for sql in _write(tmp_path, edits).values()
        for row in con.execute(_render(sql)).fetchall()
    ]
    expected = [
        (f.edit_id, f.edit_type, f.rssd_id, f.report_date, f.status, f.item_values)
        for f in check(EXAMPLE_ITEMS, edits).failures
    ]
    assert expected and sorted(found) == sorted(expected)


@pytest.mark.parametrize("dialect", DIALECTS)
def test_every_dialect_reads_the_two_models(tmp_path: Path, dialect: str) -> None:
    files = _write(tmp_path, read_edits_csv(EXAMPLE_EDITS), dialect)
    assert len(files) == 7
    for name, text in files.items():
        assert text.count("{{ ref('tieout_items') }} AS i") == 1
        assert text.count("{{ ref('tieout_periods') }} AS p") == (name != ONE_VALUE)
        # dbt puts the query inside another one, so it must be one statement with no ";".
        sql = _render(text)
        assert not sql.rstrip().endswith(";")
        sqlglot.parse_one(f"SELECT COUNT(*) FROM (\n{sql}\n) AS t", read=dialect)


def test_only_validity_edits_are_errors(tmp_path: Path) -> None:
    formula = "cc:RCON2170[P0] > 0"
    files = _write(tmp_path, [Edit("V", "validity", formula), Edit("Q", "quality", formula)])
    assert "severity='error'" in files["tieout_edit_v"]
    assert "'tieout_checks_validity'" in files["tieout_edit_v"]
    assert "severity='warn'" in files["tieout_edit_q"]
    assert "severity='error'" in files[HAS_ROWS] and "severity='error'" in files[ONE_VALUE]


def test_braces_in_an_edit_are_not_read_as_jinja(tmp_path: Path, con) -> None:
    value = "{{ x }} {% y %} {# z #} {{{"
    edit = Edit("T-1", "validity", f"cc:TEXT4087[P0] <> '{value}'", message="See {{ note }}")
    load_rows(con, [(1, "2026-06-30", "TEXT4087", value)])
    text = _write(tmp_path, [edit])["tieout_edit_t_1"]
    rows = con.execute(_render(text)).fetchall()
    assert [row[5] for row in rows] == [f"TEXT4087@P0={value}"]


def test_edits_never_share_a_file(tmp_path: Path) -> None:
    """Also when the names differ only in punctuation or case, or an edit is repeated."""
    ids = ["R1.1", "R1-1", "r1_1", "R1.1", "..", "R1.1.2"]
    files = _write(tmp_path, [Edit(i, "validity", "cc:RCON2170[P0] > 0") for i in ids])
    written = [re.search(r"'(.*)' AS edit_id", text) for text in files.values()]
    assert [match.group(1) for match in written if match] == ids
    assert "tieout_edit_edit" in files and "tieout_edit_r1_1_4" in files


def test_the_data_tests(tmp_path: Path, con) -> None:
    files = _write(tmp_path, [Edit("V", "validity", "cc:RCON2170[P0] > 0")])
    good = [(1, "2026-06-30", "RCON2170", 5), (1, "2026-06-30", "RCON2170", 5)]

    def rows(name: str) -> int:
        return len(con.execute(_render(files[name])).fetchall())

    load_rows(con, good)
    assert (rows(HAS_ROWS), rows(ONE_VALUE)) == (0, 0)
    load_rows(con, [*good, (1, "2026-06-30", "RCON2170", 7)])
    assert (rows(HAS_ROWS), rows(ONE_VALUE)) == (0, 1)
    load_rows(con, good, report_date="2026-09-30")  # no rows on the date to check
    assert (rows(HAS_ROWS), rows("tieout_edit_v")) == (1, 0)


def test_writing_again_replaces_only_tieouts_tests(tmp_path: Path) -> None:
    formula = "cc:RCON2170[P0] > 0"
    _write(tmp_path, [Edit("OLD", "validity", formula), Edit("KEPT", "validity", formula)])
    own = tmp_path / "pkg" / "tests" / "mine.sql"
    own.write_text("SELECT 1 WHERE FALSE", encoding="utf-8")
    _write(tmp_path, [Edit("KEPT", "validity", formula)])
    names = {path.stem for path in (tmp_path / "pkg" / "tests").glob("*.sql")}
    assert names == {"mine", "tieout_edit_kept", HAS_ROWS, ONE_VALUE}


def test_folders_and_files_tieout_did_not_write_are_left_alone(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = tmp_path / "dbt_project.yml"
    project.write_text("name: my_project\n", encoding="utf-8")
    assert main(["dbt", str(EXAMPLE_EDITS), "--out-dir", str(tmp_path)]) == 2
    assert "is not empty and was not written by TieOut" in capsys.readouterr().err
    assert [path.name for path in tmp_path.iterdir()] == ["dbt_project.yml"]
    assert main(["dbt", str(EXAMPLE_EDITS), "--out-dir", str(project)]) == 2

    edits = [Edit("V", "validity", "cc:RCON2170[P0] > 0")]
    _write(tmp_path, edits)
    clash = tmp_path / "pkg" / "tests" / "tieout_edit_v.sql"
    clash.write_text("SELECT 'mine'", encoding="utf-8")
    with pytest.raises(DbtPackageError, match="was not written by TieOut"):
        _write(tmp_path, edits)
    assert clash.read_text(encoding="utf-8") == "SELECT 'mine'"


def test_cli_names_the_edits_left_out(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "tieout_checks"
    args = ["dbt", str(EXAMPLE_EDITS), "--dialect", "snowflake", "--out-dir", str(out)]
    assert main(args) == 0
    assert "Wrote 5 edit test(s) and 2 data test(s)" in capsys.readouterr().err
    readme = (out / "README.md").read_text(encoding="utf-8")
    assert "dbt tests for Snowflake, and 1 not compiled" in readme
    assert "- EX-06 (validity): references with dimensions" in readme


def test_no_package_is_written_when_no_edit_compiles(tmp_path: Path) -> None:
    with pytest.raises(DbtPackageError, match="no edit could be compiled"):
        _write(tmp_path, [Edit("V", "validity", "cc:RCON2170[P0] >")])
    assert not (tmp_path / "pkg").exists()


# -- In a real dbt project, when dbt-duckdb is installed ---------------------------------


@pytest.mark.skipif(find_spec("dbt") is None, reason="dbt-duckdb is not installed")
def test_the_guide_works_in_a_dbt_project(tmp_path: Path) -> None:
    """Follow docs/dbt.md with the example data and compare with ``tieout check``."""
    guide = (ROOT / "docs" / "dbt.md").read_text(encoding="utf-8")
    items_sql, periods_sql = re.findall(r"```sql\n(.*?)```", guide, re.DOTALL)
    packages = re.search(r"```yaml\n(.*?)```", guide, re.DOTALL)
    assert packages is not None
    models = tmp_path / "models"
    models.mkdir()
    (models / "tieout_items.sql").write_text(items_sql, encoding="utf-8")
    (models / "tieout_periods.sql").write_text(periods_sql, encoding="utf-8")
    (models / "my_call_report_items.sql").write_text(
        "SELECT rssd_id AS bank_id, report_date AS period_end, mdrm AS item, value AS amount "
        f"FROM read_csv('{EXAMPLE_ITEMS}', all_varchar=true)",
        encoding="utf-8",
    )
    (tmp_path / "packages.yml").write_text(packages.group(1), encoding="utf-8")
    (tmp_path / "dbt_project.yml").write_text(
        "name: bank\nversion: '1.0'\nconfig-version: 2\nprofile: bank\n", encoding="utf-8"
    )
    (tmp_path / "profiles.yml").write_text(
        "bank:\n  target: dev\n  outputs:\n    dev: {type: duckdb, path: bank.duckdb}\n",
        encoding="utf-8",
    )
    edits = read_edits_csv(EXAMPLE_EDITS)
    braces = Edit("B-1", "validity", "cc:RCON2170[P0] < 0", message="{{ no_such_macro() }} {% x")
    write_dbt_package(compile_edits([*edits, braces]), tmp_path / "tieout_checks")

    dbt = shutil.which("dbt", path=str(Path(sys.executable).parent))
    assert dbt is not None
    env = {**os.environ, "DBT_PROFILES_DIR": str(tmp_path), "DBT_SEND_ANONYMOUS_USAGE_STATS": "0"}

    def run(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([dbt, *args], cwd=tmp_path, env=env, capture_output=True, text=True)

    deps = run("deps")
    assert deps.returncode == 0, deps.stdout
    build = ["build", "--select", "+tieout_periods", "--store-failures", "--vars"]
    result = run(*build, "{report_date: 2026-06-30}")
    assert result.returncode == 1, result.stdout  # validity edits fail

    def statuses() -> dict[str, str]:
        results = json.loads((tmp_path / "target" / "run_results.json").read_text())["results"]
        names = [(r["unique_id"].split("."), r["status"]) for r in results]
        return {parts[2]: status for parts, status in names if parts[0] == "test"}

    assert statuses() == {
        "tieout_edit_ex_01": "fail",
        "tieout_edit_ex_02": "fail",
        "tieout_edit_ex_03": "warn",
        "tieout_edit_ex_04": "warn",
        "tieout_edit_ex_05": "warn",
        "tieout_edit_b_1": "fail",
        HAS_ROWS: "pass",
        ONE_VALUE: "pass",
    }
    con = duckdb.connect(str(tmp_path / "bank.duckdb"))
    stored = [
        row
        for n in range(1, 6)
        for row in con.execute(f"FROM main_dbt_test__audit.tieout_edit_ex_0{n}").fetchall()
    ]
    con.close()
    report = check(EXAMPLE_ITEMS, edits, report_date=max(row[3] for row in stored))
    assert stored == [
        (f.edit_id, f.edit_type, f.rssd_id, f.report_date, f.status, f.item_values)
        for f in report.failures
    ]

    result = run("test", "--select", "tag:tieout_checks_quality")
    assert result.returncode == 0, result.stdout  # quality edits only warn
    assert len(statuses()) == 3
    result = run(*build, "{report_date: 2030-06-30}")  # no rows on this date
    assert result.returncode == 1 and statuses()[HAS_ROWS] == "fail"
