"""Write the compiled checks as a dbt package.

Each check becomes one singular dbt data test: a SQL file that returns the rows that
do not pass. The tests read two models in the user's own dbt project, named
``tieout_items`` and ``tieout_periods`` like the relations the checks read, so dbt
runs them after those models are built.

A validity edit that does not pass is an error in dbt, and any other edit is a
warning. This is the default of ``tieout check`` too, where only validity edits fail
the run. Two more tests stand in for what ``tieout check`` verifies about the data
itself: that there is something to check, and that every item has one value.
"""

from __future__ import annotations

import re
from pathlib import Path

from ._version import __version__
from .compiler import (
    _DIALECT_TITLES,
    ITEMS_RELATION,
    PERIODS_RELATION,
    CompiledCheck,
    CompileResult,
    _one_line,
)

__all__ = ["PACKAGE_NAME", "DbtPackageError", "write_dbt_package"]

PACKAGE_NAME = "tieout_checks"
"""The name of the dbt package, and the tag on every test in it."""

_MARKER = f"Written by TieOut {__version__}"
_MARKER_PREFIX = "Written by TieOut "

_DATA_TESTS = {
    # An edit that does not run returns no rows, which dbt reports as a pass. Without this
    # test, a run on no data at all would look clean.
    "tieout_data_has_rows_to_check": f"""\
-- Fails when no institution and report date in {PERIODS_RELATION} has any row in
-- {ITEMS_RELATION}. The edits would then pass without checking anything.
SELECT counted.matching_rows
FROM (
    SELECT COUNT(*) AS matching_rows
    FROM {PERIODS_RELATION} AS p
    INNER JOIN {ITEMS_RELATION} AS i
        ON i.rssd_id = p.rssd_id
        AND i.report_date = p.report_date
) AS counted
WHERE counted.matching_rows = 0
""",
    "tieout_data_has_one_value_per_item": f"""\
-- Returns every item with more than one value for the same institution and report
-- date. A check would read only one of them.
SELECT
    i.rssd_id,
    i.report_date,
    i.mdrm,
    COUNT(DISTINCT i.value) AS different_values
FROM {ITEMS_RELATION} AS i
GROUP BY i.rssd_id, i.report_date, i.mdrm
HAVING COUNT(DISTINCT i.value) > 1
""",
}


class DbtPackageError(ValueError):
    """Raised when the dbt package cannot be written to the folder given."""


def write_dbt_package(
    result: CompileResult, out_dir: str | Path, *, generated_from: str = ""
) -> list[Path]:
    """Write the checks in ``result`` as a dbt package and return the test files written.

    ``out_dir`` must be new, empty, or a package TieOut wrote before. In that last case
    the tests TieOut wrote are replaced, so an edit that is no longer published does not
    stay behind. Files TieOut did not write are left alone.

    Raises :class:`DbtPackageError` for any other folder, and when there is no check to
    write.
    """
    if not result.checks:
        raise DbtPackageError("no edit could be compiled, so there are no dbt tests to write")
    out = Path(out_dir)
    project_file = out / "dbt_project.yml"
    if out.exists() and not out.is_dir():
        raise DbtPackageError(f"{out} is a file, not a folder")
    if out.is_dir() and any(out.iterdir()) and not _is_ours(project_file):
        raise DbtPackageError(
            f"{out} is not empty and was not written by TieOut; choose a new folder"
        )
    tests = out / "tests"
    tests.mkdir(parents=True, exist_ok=True)
    for old in sorted(tests.glob("*.sql")):
        if _is_ours(old):
            old.unlink()

    files = {name: _data_test(sql) for name, sql in _DATA_TESTS.items()}
    for check in result.checks:
        files[_test_name(check.edit.edit_id, files)] = _edit_test(check)

    project_file.write_text(_project_yml(), encoding="utf-8")
    (out / "README.md").write_text(_readme(result, generated_from), encoding="utf-8")
    written = []
    for name, text in files.items():
        path = tests / f"{name}.sql"
        if path.exists():
            raise DbtPackageError(f"{path} exists and was not written by TieOut; move it first")
        path.write_text(text, encoding="utf-8")
        written.append(path)
    return written


def _is_ours(path: Path) -> bool:
    """Whether TieOut wrote this file, judging by its first line."""
    if not path.is_file():
        return False
    with path.open(encoding="utf-8", errors="replace") as handle:
        return _MARKER_PREFIX in handle.readline()


def _test_name(edit_id: str, taken: dict[str, str]) -> str:
    """A dbt test name for an edit: unique, also where file names ignore case."""
    plain = re.sub(r"[^A-Za-z0-9]+", "_", edit_id).strip("_").lower() or "edit"
    name, n = f"tieout_edit_{plain}", 2
    while name in taken:
        name, n = f"tieout_edit_{plain}_{n}", n + 1
    return name


def _escape_jinja(sql: str) -> str:
    """Keep dbt from reading braces in a formula or message as a Jinja template.

    dbt renders the whole file, SQL comments included.
    """
    return re.sub(r"\{(?=[{%#])", "{{ '{' }}", sql)


def _ref(sql: str, relations: tuple[str, ...] = (PERIODS_RELATION, ITEMS_RELATION)) -> str:
    """Point the relations a test reads at the dbt models of the same names."""
    for relation in relations:
        sql, count = re.subn(
            rf"^( *(?:FROM|(?:LEFT|INNER) JOIN) ){relation}(?= AS [ip]$)",
            rf"\1{{{{ ref('{relation}') }}}}",
            sql,
            flags=re.MULTILINE,
        )
        if count != 1:  # pragma: no cover - guards against a change in the compiled SQL
            raise DbtPackageError(f"expected a test to read {relation} once, found {count}")
    return sql


def _test_file(config: str, sql: str) -> str:
    return f"{{# {_MARKER}. Changes are lost when it is written again. #}}\n{config}\n{sql}"


def _data_test(sql: str) -> str:
    config = f"{{{{ config(severity='error', tags=['{PACKAGE_NAME}']) }}}}"
    relations = tuple(r for r in (PERIODS_RELATION, ITEMS_RELATION) if f" {r} AS " in sql)
    return _test_file(config, _ref(sql, relations))


def _edit_test(check: CompiledCheck) -> str:
    severity = "error" if check.edit.edit_type == "validity" else "warn"
    tag = re.sub(r"[^a-z0-9]+", "_", check.edit.edit_type.lower()).strip("_") or "other"
    config = (
        f"{{{{ config(severity='{severity}', tags=['{PACKAGE_NAME}', '{PACKAGE_NAME}_{tag}']) }}}}"
    )
    return _test_file(config, _ref(_escape_jinja(check.sql)) + "\n")


def _project_yml() -> str:
    return (
        f"# {_MARKER}\n"
        f"name: {PACKAGE_NAME}\n"
        f'version: "{__version__}"\n'
        "config-version: 2\n"
        'test-paths: ["tests"]\n'
    )


def _readme(result: CompileResult, generated_from: str) -> str:
    source = f" from {_one_line(generated_from)}" if generated_from else ""
    lines = [
        f"<!-- {_MARKER} -->",
        "# Call Report edit checks",
        "",
        f"{len(result.checks)} edits compiled{source} into dbt tests for "
        f"{_DIALECT_TITLES[result.dialect]}, and {len(result.skipped)} not compiled.",
        "",
        f"The tests read two models that your dbt project must have: `{ITEMS_RELATION}` and "
        f"`{PERIODS_RELATION}`. See "
        "https://github.com/sathishkumargarlapati/tieout/blob/main/docs/dbt.md.",
        "",
    ]
    if result.skipped:
        lines += ["## Edits not compiled", "", "These edits have no test in this package:", ""]
        lines += [
            f"- {_one_line(skipped.edit.edit_id)} ({_one_line(skipped.edit.edit_type)}): "
            f"{_one_line(skipped.reason)}"
            for skipped in result.skipped
        ]
        lines.append("")
    return "\n".join(lines)
