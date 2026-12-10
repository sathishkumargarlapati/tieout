# Preparing your data

TieOut checks a single long table. Each row is one item, for one institution, on one report date:

| rssd_id | report_date | mdrm | value |
|---|---|---|---|
| 9000001 | 2026-06-30 | RCON2170 | 262500 |
| 9000001 | 2026-06-30 | RCON2160 | 1350 |
| 9000001 | 2026-03-31 | RCON2170 | 250000 |

- **rssd_id** identifies the institution, normally by its RSSD ID. Any stable identifier works.
- **report_date** is the report date (a quarter-end). Use `YYYY-MM-DD`. `MM/DD/YYYY` and `YYYYMMDD` are also accepted.
- **mdrm** is the eight-character MDRM identifier of the item, such as `RCON2170`. Case and surrounding spaces don't matter.
- **value** is the value as it will be reported: a number, text, or `true`/`false`.

The table can be a CSV file, a Parquet file, or a table or view in a DuckDB database. Your own column names work too:

```bash
tieout check --data items.parquet --edits edits.csv \
  --entity-column bank_id --date-column period_end --item-column item --value-column amount
```

## Include the quarters the edits compare against

Some edits compare this quarter with earlier ones, for example `cc:RCON2170[P0] <> cc:RCON2170[-P1Q]`. Include the earlier quarters in the data, and use `--report-date` to check only the latest:

```bash
tieout check --data items.parquet --edits edits.csv --report-date 2026-09-30
```

If an earlier quarter is missing, an edit that needs it does not run. This follows the specification's rule for missing items. So that a missing quarter is not mistaken for a pass, `tieout check` names every report date the edits read that has no rows in the data, with the edits that read it:

```text
2 edit(s) read report dates that are not in the data: 2026-03-31 (EX-04, EX-05). An edit does not run when an item it reads is missing, so add those report dates to the data to check them.
```

A date is named only when no institution has any row for it. One institution without an earlier quarter, such as a bank that opened this quarter, is normal and is not reported. Python callers find the same list in `CheckReport.missing_dates`.

## One value per item

Each institution, report date and item may have only one value. If the same item has two different values, TieOut stops instead of guessing which one is right. It says how many items are affected and names the first five with their values:

```text
tieout: error: 2 item(s) have more than one value for the same institution and report date: 1 2026-06-30 RCON2160 has 1 and 2; 2 2026-06-30 RCON2170 has 5 and 7
```

Repeated rows with the same value are accepted.

## When a row cannot be read

TieOut stops before running any edit if a row has no institution, no MDRM item, or a report date it cannot read. The message counts the rows and shows examples, so you can find them in your data: up to five of the report dates as written (`(empty)` for a blank one), or the institution and date of rows with no item.

## Units

Most edits compare items with each other, so units don't matter. An edit that compares an amount with a fixed number does depend on units. Such edits are written for the XBRL reports the agencies receive, in which amounts are in dollars. If your amounts are in thousands, as in the CDR's bulk download files, review those edits before relying on them.

## Exit status

`tieout check` tells a data pipeline how the run went:

| Status | Meaning |
|---|---|
| 0 | The edits ran and none of the selected kind failed (`--fail-on`, validity by default) |
| 1 | The edits ran and an edit failed |
| 2 | The run could not be trusted: bad input, a check that failed to run, or nothing was checked |

Nothing was checked when `--report-date` matches no rows, the data is empty, or no edit could be compiled. These stop the run with status 2 even with `--fail-on never`, because a run that checked nothing has not passed. A value for `--types` that matches no edit stops it too, and the message lists the types the edits have.

## Running the SQL yourself

`tieout compile` writes a SQL script with one standalone query per edit. To run it in DuckDB yourself, first create the two relations it reads:

```sql
CREATE VIEW tieout_items AS
SELECT bank_id AS rssd_id, period_end AS report_date, item AS mdrm, amount AS value
FROM my_call_report_items;

CREATE VIEW tieout_periods AS
SELECT DISTINCT rssd_id, report_date FROM tieout_items
WHERE report_date = DATE '2026-09-30';
```

Each query returns the institutions and report dates where its edit does not pass.

To run the checks in Snowflake, BigQuery or Databricks instead, see [Running the checks in Snowflake](snowflake.md), [Running the checks in BigQuery](bigquery.md) or [Running the checks in Databricks](databricks.md).

## From Python

```python
from datetime import date

import tieout

edits = tieout.read_edits_csv("edits.csv")
report = tieout.check("items.parquet", edits, report_date=date(2026, 9, 30))

print(report.summary())
for failure in report.failures:
    print(failure.edit_id, failure.edit_type, failure.rssd_id, failure.status, failure.item_values)
report.write_csv("failures.csv")
```
