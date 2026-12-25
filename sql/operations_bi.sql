-- DuckDB. Run from a directory containing runs/ with complete, non-overlapping
-- operational batches. Keep replay and synthetic directories separate.
WITH alerts AS (
    SELECT * FROM read_parquet('runs/*/bi/alerts.parquet', filename = true)
    WHERE NOT contains(replace(filename, chr(92), '/'), '.partial/')
      AND schema_version = '1' AND NOT synthetic_reference
)
SELECT CAST(window_utc AS TIMESTAMPTZ) AT TIME ZONE 'UTC' AS window_start_utc,
       severity, rule_id, decision,
       count(DISTINCT alert_id) AS alert_windows
FROM alerts
GROUP BY ALL
ORDER BY window_start_utc DESC, severity, rule_id, decision;
