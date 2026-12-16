sql: SELECT sqlite_version() AS v, (SELECT COUNT(*) FROM contact_history) AS ch_rows, (SELECT COUNT(*) FROM contact_history WHERE name_key IS NULL AND firm_name IS NOT NULL) AS keys_pending, (SELECT COUNT(DISTINCT name_key) FROM contact_history) AS distinct_keys
sql: SELECT tbl, idx, stat FROM sqlite_stat1 WHERE tbl IN ('contact_history','messages','replies','events') ORDER BY tbl, idx
sql: SELECT key, value FROM kv WHERE key IN ('ops_analyze_on','ch_name_key_rules')
