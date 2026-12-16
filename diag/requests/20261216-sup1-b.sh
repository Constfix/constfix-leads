# SUPPLY1: CH budget use + yield (read-only)
sql: SELECT key, value FROM kv WHERE key LIKE 'finder_used:%' AND key >= 'finder_used:' ORDER BY substr(key, -10) DESC, key LIMIT 24
sql: SELECT substr(ts,1,13) hr, COUNT(*) runs, SUM(json_extract(data,'$.requests')) req, SUM(json_extract(data,'$.added')) added, substr(MAX(data),1,200) last FROM events WHERE type='ch_run' AND ts >= '2026-12-16 00:00' GROUP BY hr ORDER BY hr
sql: SELECT substr(created_at,1,13) hr, COALESCE(substr(source,1,instr(source||':',':')-1),'-') src, COUNT(*) n FROM firms WHERE created_at >= '2026-12-16 00:00' GROUP BY hr, src ORDER BY hr, n DESC
sql: SELECT substr(e.ts,1,13) hr, COALESCE(substr(f.source,1,instr(f.source||':',':')-1),'-') src, json_extract(e.data,'$.channel') ch, COUNT(*) n FROM events e JOIN firms f ON f.id=e.firm_id WHERE e.type='verified' AND e.ts >= '2026-12-16 00:00' GROUP BY hr, src, ch ORDER BY hr, src
sql: SELECT substr(e.ts,1,13) hr, COUNT(*) rejected, SUM(json_extract(e.data,'$.reason') LIKE '%area%') area, SUM(json_extract(e.data,'$.reason') LIKE '%corporate%') pecr, SUM(json_extract(e.data,'$.reason') LIKE '%no usable form%') noform FROM events e WHERE e.type='rejected' AND e.ts >= '2026-12-16 00:00' GROUP BY hr ORDER BY hr
sql: SELECT key, substr(value,1,120) v FROM kv WHERE key LIKE 'guess%' OR key LIKE 'finder_guess%' OR key LIKE '%officer%' ORDER BY key DESC LIMIT 12
