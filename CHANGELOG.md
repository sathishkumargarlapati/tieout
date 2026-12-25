# Changelog

## 0.2.0 (unreleased)

The second module: Ground Truth.

- `tieout ground-truth` runs the compiled validity edits on every institution's public Call Report for a quarter. It reports how often TieOut agrees with the reports the agencies accepted, and lists every disagreement with an example institution and the values involved. Writes `ground-truth.md`, `ground-truth.csv` and `failures.csv`.
- `tieout bulk` converts the FFIEC CDR bulk download ("Call Reports -- Single Period", tab-delimited) into TieOut's long format, as Parquet or CSV. It handles the files' documented quirks (line breaks and tabs inside text values, `CONF` for confidential values, schedules split into parts, items repeated across schedules) and counts every repair.
- `--only-rssd` limits a ground-truth run to a list of institutions, for example the filers of one form.
- Each compiled check now also has a counted form (`CompiledCheck.summary_sql`): how many institutions the edit ran on, and how many passed, failed or could not be evaluated.
- Python API: `tieout.load_bulk` and `tieout.run_ground_truth`.
- A run that checked nothing is no longer reported as a pass. `tieout check` used to print "Every edit that ran passed." and exit with status 0 when `--report-date` matched no rows, the data was empty, or no edit could be compiled. It now says why nothing was checked, lists the report dates in the data, and exits with status 2, even with `--fail-on never`. `tieout ground-truth` exits with status 2 when no edit ran on any institution.
- `--types` with a value that matches no edit, such as `validty`, is now an error that lists the types found, in `extract`, `compile`, `check` and `ground-truth`. An edit file with no edits is an error too.
- `CheckReport.nothing_checked` and `CheckReport.dates_in_data` report the same thing to Python callers.
- `tieout compile --dialect snowflake` writes the checks in Snowflake SQL, to run where the data already is. The checks read the same two relations and return the same columns as the DuckDB checks. A division by zero is reported as an error for that institution instead of stopping the query. Python: `compile_edits(..., dialect="snowflake")` and `tieout.compiler.DIALECTS`. See [Running the checks in Snowflake](docs/snowflake.md).
- `tieout compile --dialect bigquery` writes the checks in BigQuery's GoogleSQL. The checks read the same two relations and return the same columns as the DuckDB checks. Item columns get plain names such as `RCON2170_P1Q`, because BigQuery column names cannot contain `@` or `/`; `item_values` keeps the official notation. A division by zero, or the square root of a negative number, is reported as an error for that institution instead of stopping the query. See [Running the checks in BigQuery](docs/bigquery.md).
- `tieout compile --dialect databricks` writes the checks in Databricks SQL. The checks read the same two relations and return the same columns as the DuckDB checks, and item columns keep the official notation. A division by zero is reported as an error for that institution instead of stopping the query when ANSI mode is on. See [Running the checks in Databricks](docs/databricks.md).
- Errors about the data now show the rows behind them. A report date that cannot be read is quoted as written (up to five examples) with the formats that are accepted. A row with no institution and a row with no MDRM item are counted separately, and rows with no item give their institution and date. Items with more than one value are counted, and the first five are listed with their values.
- `tieout check` now names the earlier report dates that edits read but the data leaves out, such as last quarter or last year end, with the edits that read them. An edit that compares with a missing quarter does not run, so before this a run on one quarter's data could look clean while those edits never ran. A date is named only when no institution has any row for it. `CheckReport.missing_dates` and `CompiledCheck.periods` give the same information to Python callers.
- `tieout dbt` writes the checks as a dbt package, with one dbt test per edit, in any dialect `tieout compile` writes. The tests read two models in your dbt project, `tieout_items` and `tieout_periods`. A validity edit that does not pass is an error in dbt and any other edit is a warning. Two more tests fail when there is nothing to check and when an item has more than one value. Edits that cannot be compiled are listed in the package's README. Python: `tieout.write_dbt_package`. See [Running the checks with dbt](docs/dbt.md).

## 0.1.0 (unreleased)

The first module: the rule compiler.

- `tieout extract` reads the Call Report edits (formula, type and published message) from the FFIEC's XBRL taxonomy, either the zip file or an unpacked folder, into a CSV file people can review.
- `tieout compile` turns each edit into one readable, standalone DuckDB SQL query. The query names the edit, quotes the official formula and lists the items it reads, named from the Federal Reserve's MDRM dictionary when that is supplied.
- `tieout check` runs the edits against a CSV file, a Parquet file or a DuckDB table. It shows the values behind every failure and exits with status 1 when a validity edit fails.
- `tieout mdrm` looks items up in the MDRM dictionary.
- Parses the edit formula language described in the FFIEC CDR Interchange Specification: periods such as `-P1Q` and `-P1Y/-06-end`, `If`, the `Exists` family, and math, date and text functions.
- Edits that cannot be compiled yet are listed with a reason and are never dropped silently.
