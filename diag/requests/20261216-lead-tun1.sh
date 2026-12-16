sql: SELECT key, substr(value,1,80) v FROM kv WHERE key LIKE 'finder_used:ch_requests:%' ORDER BY key DESC LIMIT 2
sql: SELECT ts, type, substr(data,1,200) FROM events WHERE type IN ('ch_run','tunables_loaded','tunables') ORDER BY ts DESC LIMIT 4
