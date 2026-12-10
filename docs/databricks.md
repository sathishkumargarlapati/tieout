# Running the checks in Databricks

`tieout compile` can write the checks in Databricks SQL, so they run where the data already is:

```bash
tieout compile edits.csv --mdrm MDRM.zip --as-of 2026-09-30 --dialect databricks --out checks.sql
```

The script reads the same two relations as the DuckDB checks, and each check returns the same columns: `edit_id`, `edit_type`, `rssd_id`, `report_date`, `status` and `item_values`.

## Create the two relations

Create `tieout_items` and `tieout_periods` as views over your own table, in the catalog and schema where you will run the script:

```sql
USE CATALOG my_catalog;
USE SCHEMA my_schema;

CREATE OR REPLACE VIEW tieout_items AS
SELECT bank_id AS rssd_id, CAST(period_end AS DATE) AS report_date, UPPER(TRIM(item)) AS mdrm, amount AS value
FROM my_call_report_items;

CREATE OR REPLACE VIEW tieout_periods AS
SELECT DISTINCT rssd_id, report_date FROM tieout_items
WHERE report_date = DATE '2026-09-30';
```

[Preparing your data](your-data.md) describes the columns. Include the earlier quarters the edits compare against in `tieout_items`, and only the report date to check in `tieout_periods`. `value` can be a `STRING` or a number column.

Unlike `tieout check`, the SQL does not check the data before it runs. Make sure each institution, report date and item has one value: if an item has two, a check reads one of them.

## Run the script

The checks name the two relations without a catalog or schema, so run the script where `USE CATALOG` and `USE SCHEMA` point to the views, or add those two lines at the top of the script. The script holds one query per edit, separated by semicolons. Run it in the SQL editor or a notebook. Each query returns the institutions and report dates where its edit does not pass. An empty result means the edit passed, or did not run because an item it uses was not reported.

## How the Databricks SQL differs

The checks mean the same thing in both dialects. Where Databricks SQL needs different syntax, TieOut writes it:

| DuckDB | Databricks |
|---|---|
| `"RCON2170@-P1Q"` (column names) | `` `RCON2170@-P1Q` ``. The names keep the official notation. |
| `'O''Hare'` | `'O\'Hare'`, because a backslash starts an escape in Databricks strings, and `'O''Hare'` would be read as two strings joined: `OHare` |
| `ANY_VALUE(i.value) FILTER (WHERE ...)` | `MAX(CASE WHEN ... THEN i.value END)`, as for Snowflake and BigQuery |
| `COUNT(*) FILTER (WHERE ...)` | `COUNT(CASE WHEN ... THEN 1 END)` |
| `report_date - INTERVAL 3 MONTH` | `add_months(report_date, -3)`, which returns a `DATE` |
| `report_date - INTERVAL 1 DAY` | `date_add(report_date, -1)` |
| `TRY_CAST(value AS DOUBLE)` | `TRY_CAST(CAST(value AS STRING) AS DOUBLE)`, because Databricks cannot convert a number to a `DATE` |
| `VARCHAR`, `INTEGER` | `STRING`, `INT`, because Databricks accepts `VARCHAR` only with a length |
| `trunc(x)`, `trunc(x, 2)` | `CASE WHEN x >= 0 THEN floor(x) ELSE ceil(x) END`, and the same after multiplying by `power(10, 2)`, because Databricks' `trunc` works only on dates |
| `WHERE passed IS NOT TRUE` | `WHERE NOT COALESCE(passed, FALSE)`, as for Snowflake and BigQuery |

Some results can differ, because the two databases treat them differently:

- **Division by zero.** With ANSI mode on, Databricks stops the whole query when it divides by zero. The Databricks checks divide by `NULLIF(divisor, 0)`, so an institution whose divisor is zero gets status `error` and the others are still checked, whether ANSI mode is on or off. DuckDB divides by zero without stopping and gives infinity.
- **`Concatenate` with a value that is missing.** Databricks' `concat` returns NULL when any argument is NULL, so the edit gets status `error`. DuckDB's skips that argument.

Unlike Snowflake and BigQuery, Databricks gives the same results as DuckDB for the square root of a negative number (NaN) and for `Min` and `Max` with a value that is not a number (the value is skipped).

## How it is tested

TieOut's tests do not use a Databricks workspace. Each Databricks check is parsed as Databricks SQL and translated back into DuckDB with [sqlglot](https://github.com/tobymao/sqlglot), then run on synthetic data and compared with the DuckDB check.

Databricks SQL is built on [Apache Spark](https://spark.apache.org/) SQL. When PySpark is installed (`pip install pyspark`, which needs Java), the tests also run every check on a local Spark session with ANSI mode on and compare its results with DuckDB's. PySpark is not a TieOut dependency, and those tests are skipped without it. If the checks give unexpected results in your Databricks workspace, please [open an issue](https://github.com/sathishkumargarlapati/tieout/issues).

## Sources

- [Databricks: String type](https://docs.databricks.com/aws/en/sql/language-manual/data-types/string-type) (string literals and escapes)
- [Databricks: Identifiers](https://docs.databricks.com/aws/en/sql/language-manual/sql-ref-identifiers)
- [Databricks: try_cast](https://docs.databricks.com/aws/en/sql/language-manual/functions/try_cast) and [cast](https://docs.databricks.com/aws/en/sql/language-manual/functions/cast)
- [Databricks: add_months](https://docs.databricks.com/aws/en/sql/language-manual/functions/add_months) and [date_add](https://docs.databricks.com/aws/en/sql/language-manual/functions/date_add)
- [Databricks: / (slash sign) operator](https://docs.databricks.com/aws/en/sql/language-manual/functions/slashsign) and [ANSI compliance](https://docs.databricks.com/aws/en/sql/language-manual/sql-ref-ansi-compliance)
- [Databricks: trunc](https://docs.databricks.com/aws/en/sql/language-manual/functions/trunc)
- [Databricks: concat](https://docs.databricks.com/aws/en/sql/language-manual/functions/concat)
- [Databricks: USE CATALOG](https://docs.databricks.com/aws/en/sql/language-manual/sql-ref-syntax-ddl-use-catalog) and [USE SCHEMA](https://docs.databricks.com/aws/en/sql/language-manual/sql-ref-syntax-ddl-use-schema)
