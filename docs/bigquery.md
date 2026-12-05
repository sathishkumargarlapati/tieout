# Running the checks in BigQuery

`tieout compile` can write the checks in BigQuery's GoogleSQL, so they run where the data already is:

```bash
tieout compile edits.csv --mdrm MDRM.zip --as-of 2026-09-30 --dialect bigquery --out checks.sql
```

The script reads the same two relations as the DuckDB checks, and each check returns the same columns: `edit_id`, `edit_type`, `rssd_id`, `report_date`, `status` and `item_values`.

## Create the two relations

Create `tieout_items` and `tieout_periods` as views over your own table, in one dataset:

```sql
CREATE OR REPLACE VIEW my_dataset.tieout_items AS
SELECT bank_id AS rssd_id, DATE(period_end) AS report_date, UPPER(TRIM(item)) AS mdrm, amount AS value
FROM my_dataset.my_call_report_items;

CREATE OR REPLACE VIEW my_dataset.tieout_periods AS
SELECT DISTINCT rssd_id, report_date FROM my_dataset.tieout_items
WHERE report_date = DATE '2026-09-30';
```

[Preparing your data](your-data.md) describes the columns. Include the earlier quarters the edits compare against in `tieout_items`, and only the report date to check in `tieout_periods`. `value` can be a `STRING` or a number column.

Unlike `tieout check`, the SQL does not check the data before it runs. Make sure each institution, report date and item has one value: if an item has two, a check reads one of them.

## Run the script

The checks name the two relations without a dataset, so tell BigQuery which dataset to use. Either add this line at the top of the script:

```sql
SET @@dataset_id = 'my_dataset';
```

or run the script with the `bq` command-line tool and its `--dataset_id` flag:

```bash
bq query --use_legacy_sql=false --dataset_id=my_dataset < checks.sql
```

The script holds one query per edit, separated by semicolons, and BigQuery runs it as a multi-statement query. Each query returns the institutions and report dates where its edit does not pass. An empty result means the edit passed, or did not run because an item it uses was not reported.

## How the BigQuery SQL differs

The checks mean the same thing in both dialects. Where GoogleSQL needs different syntax, TieOut writes it:

| DuckDB | BigQuery |
|---|---|
| `"RCON2170@-P1Q"` (column names) | `` `RCON2170_P1Q` ``, because BigQuery column names cannot contain `@`, `/`, `[` or `]`. The values shown in `item_values` keep the official notation, such as `RCON2170@-P1Q=500`. |
| `'O''Hare'` | `'O\'Hare'`, because a backslash starts an escape in BigQuery strings |
| `ANY_VALUE(i.value) FILTER (WHERE ...)` | `MAX(CASE WHEN ... THEN i.value END)` |
| `COUNT(*) FILTER (WHERE ...)` | `COUNT(CASE WHEN ... THEN 1 END)` |
| `report_date - INTERVAL 3 MONTH` | `DATE_ADD(report_date, INTERVAL -3 MONTH)`, which keeps the `DATE` type |
| `make_date(year(d), 6, 1)` | `DATE(EXTRACT(YEAR FROM d), 6, 1)` |
| `month(d)`, `year(d)`, `day(d)` | `EXTRACT(MONTH FROM d)` and so on |
| `TRY_CAST(value AS DOUBLE)` | `SAFE_CAST(CAST(value AS STRING) AS FLOAT64)`, because BigQuery cannot convert a `FLOAT64` to `BOOL` or `DATE` even with `SAFE_CAST` |
| `VARCHAR`, `BOOLEAN`, `INTEGER` | `STRING`, `BOOL`, `INT64` |
| `concat_ws('; ', ...)` | `ARRAY_TO_STRING([...], '; ')` |
| `WHERE passed IS NOT TRUE` | `WHERE NOT COALESCE(passed, FALSE)` |

Some results can differ, because the two databases treat them differently:

- **Division by zero.** BigQuery stops the whole query when it divides by zero. The BigQuery checks divide by `NULLIF(divisor, 0)`, so an institution whose divisor is zero gets status `error` and the others are still checked. DuckDB divides by zero without stopping and gives infinity.
- **Square root of a negative number.** BigQuery stops the whole query. The BigQuery checks take `Sqrt` only of a number that is not negative, so the institution gets status `error`. DuckDB gives NaN.
- **`Min` and `Max` with a value that is not a number.** BigQuery's `LEAST` and `GREATEST` return NULL when any argument is NULL, so the edit gets status `error`. DuckDB's skip that argument.
- **`Power` of a negative number to a fractional exponent.** BigQuery stops the whole query; DuckDB gives NaN. TieOut does not guard this case yet.

## How it is tested

TieOut's tests do not use a BigQuery project. Each BigQuery check is parsed as BigQuery SQL and translated back into DuckDB with [sqlglot](https://github.com/tobymao/sqlglot), which models BigQuery's behavior. The tests then run it on synthetic data and compare it with the DuckDB check. If the checks give unexpected results in your BigQuery project, please [open an issue](https://github.com/sathishkumargarlapati/tieout/issues).

## Sources

- [BigQuery: Column names](https://docs.cloud.google.com/bigquery/docs/schemas#column_names)
- [BigQuery: String literals and escape sequences](https://docs.cloud.google.com/bigquery/docs/reference/standard-sql/lexical#string_and_bytes_literals)
- [BigQuery: SAFE_CAST](https://docs.cloud.google.com/bigquery/docs/reference/standard-sql/conversion_functions#safe_casting) and [conversion rules](https://docs.cloud.google.com/bigquery/docs/reference/standard-sql/conversion_rules#casting)
- [BigQuery: DATE_ADD, DATE, LAST_DAY](https://docs.cloud.google.com/bigquery/docs/reference/standard-sql/date_functions)
- [BigQuery: arithmetic operators](https://docs.cloud.google.com/bigquery/docs/reference/standard-sql/operators#arithmetic_operators) (division by zero is an error)
- [BigQuery: SQRT, POW, LEAST, GREATEST](https://docs.cloud.google.com/bigquery/docs/reference/standard-sql/mathematical_functions)
- [BigQuery: ARRAY_TO_STRING](https://docs.cloud.google.com/bigquery/docs/reference/standard-sql/array_functions#array_to_string)
- [BigQuery: system variables](https://docs.cloud.google.com/bigquery/docs/reference/system-variables) (`@@dataset_id`)
- [bq command-line tool: --dataset_id](https://docs.cloud.google.com/bigquery/docs/reference/bq-cli-reference#dataset_id_flag)
