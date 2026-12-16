leadbot supply --report
sql: SELECT channel, status, COUNT(*) n FROM firms WHERE status IN ('verified','ready','queued') GROUP BY channel, status ORDER BY n DESC
sql: SELECT substr(ts,1,16) t, substr(data,1,220) d FROM events WHERE type IN ('forms_run','supply') ORDER BY ts DESC LIMIT 8
sql: SELECT key, value FROM overrides
sql: SELECT key, substr(value,1,200) FROM kv WHERE key LIKE 'ch_budget%' OR key LIKE 'ch:%day%' OR key LIKE 'budget:%' ORDER BY key DESC LIMIT 10
