leadbot lead_outcomes --report
leadbot lead_outcomes --report --days 7
sql: SELECT key, value FROM kv WHERE key IN ('job_last:ray_sync', 'ray_inbox:ok_at', 'lead_outcomes:inbox_backfill', 'lead_outcomes:inbox_backfill_uid')
sql: SELECT kind, source, first_touch, COUNT(*) FROM lead_outcomes GROUP BY 1, 2, 3 ORDER BY 4 DESC LIMIT 30
sql: SELECT ts, type, substr(data, 1, 250) FROM events WHERE type IN ('ray_inbox', 'lead_outcomes_backfill_error') ORDER BY id DESC LIMIT 3
