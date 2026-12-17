# Running the checks with dbt

`tieout dbt` writes the checks as a [dbt](https://docs.getdbt.com/docs/build/data-tests) package with one test per edit. The edits then run with your other dbt tests, in the warehouse your project already uses:

```bash
tieout dbt edits.csv --mdrm MDRM.zip --as-of 2026-09-30 --dialect snowflake --out-dir tieout_checks
```

`--dialect` is the SQL dialect of your dbt project's warehouse. The package holds that dialect only.

## Add the package to your project

Write the package to a folder inside your dbt project, and name it in `packages.yml`:

```yaml
packages:
  - local: tieout_checks
```

Then create the two models the tests read. `models/tieout_items.sql` has one row per institution, report date and item:

```sql
SELECT bank_id AS rssd_id, CAST(period_end AS DATE) AS report_date, UPPER(TRIM(item)) AS mdrm, amount AS value
FROM {{ ref('my_call_report_items') }}
```

`models/tieout_periods.sql` has the institutions and report dates to check:

```sql
SELECT DISTINCT rssd_id, report_date
FROM {{ ref('tieout_items') }}
WHERE report_date = CAST('{{ var("report_date") }}' AS DATE)
```

[Preparing your data](your-data.md) describes the columns. Include the earlier quarters the edits compare against in `tieout_items`, and only the report date to check in `tieout_periods`.

Install the package and run:

```bash
dbt deps
dbt build --select +tieout_periods --vars '{report_date: 2026-09-30}'
```

`dbt build` builds the two models and then runs every test that reads them. To run only the tests, use `dbt test --select tag:tieout_checks`. Each test is also tagged with its edit type, for example `tag:tieout_checks_validity`.

## Reading the results

Each edit is one test, named after its official identifier: edit `EX-01` is `tieout_edit_ex_01`. The test's SQL file names the edit, quotes its formula and lists the items it reads. If two edits would get the same name, the second ends in `_2`.

| Edit type | When it does not pass |
|---|---|
| `validity` | The test is an error, so `dbt test` fails |
| Any other, such as `quality` | The test is a warning |

This matches `tieout check`, where only validity edits fail the run by default. The rows a test returns have the same columns as the SQL checks: `edit_id`, `edit_type`, `rssd_id`, `report_date`, `status` and `item_values`. To keep them in a table, run dbt with `--store-failures`.

Two more tests check the data, and are errors when they do not pass:

- `tieout_data_has_rows_to_check`: at least one institution and report date in `tieout_periods` has a row in `tieout_items`. Without it, a run on no data would pass every edit.
- `tieout_data_has_one_value_per_item`: no item has two values for the same institution and report date.

**A passing test can mean the edit did not run.** An edit does not run for an institution when an item it uses was not reported, and dbt shows that as a pass. In particular, if an earlier quarter is missing from `tieout_items`, the edits that compare with it pass without checking anything. `tieout check` names those quarters; the dbt tests do not.

Edits this version of TieOut cannot compile have no test. The command counts them by reason, and the package's `README.md` lists each one.

## Updating the checks

Run `tieout dbt` again with the same `--out-dir` when the edits change. It replaces the tests it wrote before, so an edit that is no longer published does not stay behind. It does not change test files you added, and it refuses to write into a folder that holds anything else.

## How it is tested

When dbt is installed, TieOut's tests build a small dbt project on DuckDB with the example edits and synthetic data, and compare the rows each dbt test returns with `tieout check`. They were last run with dbt Core 1.12.8 and dbt-duckdb 1.12.0. The package has not been run on a Snowflake or BigQuery account. If the tests give unexpected results in your project, please [open an issue](https://github.com/sathishkumargarlapati/tieout/issues).

## Sources

- [dbt: Data tests](https://docs.getdbt.com/docs/build/data-tests) (a test passes when its query returns no rows)
- [dbt: severity](https://docs.getdbt.com/reference/resource-configs/severity)
- [dbt: Packages](https://docs.getdbt.com/docs/package-management) (local packages)
- [dbt: the test command](https://docs.getdbt.com/reference/commands/test)
