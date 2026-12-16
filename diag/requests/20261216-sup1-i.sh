# SUPPLY1: after release-20261216-1410 (tunables v10, live 10:16 UTC) - CH allowance in use? + form-finder re-find rate proxy (read-only)
sql: SELECT key, json_extract(value,'$.version') v, json_extract(value,'$.finder.ch_requests_per_day') chd, updated_at FROM tunables
sql: SELECT key, value FROM kv WHERE key LIKE 'finder_used:ch_requests:%' ORDER BY key DESC LIMIT 2
sql: SELECT substr(ts,1,16) t, substr(data,1,230) d FROM events WHERE type='ch_run' AND ts >= '2026-12-16 10:10' ORDER BY id
sql: SELECT COALESCE(substr(source,1,instr(source||':',':')-1),'-') src, COUNT(*) n FROM firms WHERE created_at >= '2026-12-16 10:16' GROUP BY src ORDER BY n DESC
sql: SELECT json_extract(e.data,'$.channel') ch, COUNT(*) n FROM events e WHERE e.type='verified' AND e.ts >= '2026-12-16 10:16' GROUP BY ch
leadbot forms.formfind --days 7 --limit 30
