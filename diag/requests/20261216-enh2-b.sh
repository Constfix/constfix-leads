sql: SELECT substr(ts,1,10) day, note, COUNT(*) n, SUM(units) u, MIN(substr(ts,12,5)) first, MAX(substr(ts,12,5)) last FROM spend WHERE provider='brave' AND ts >= datetime('now','-2 days') GROUP BY 1,2 ORDER BY 1,2
sql: SELECT ts, source, substr(data,1,200) d FROM events WHERE type='source_error' AND source='ctlog' ORDER BY id DESC LIMIT 8
sql: SELECT key, substr(value,1,200) v FROM kv WHERE key LIKE 'ctlog_%' AND key NOT LIKE 'ctlog_maxid:%' ORDER BY key
sql: SELECT key, value FROM kv WHERE key LIKE 'ctlog_maxid:%' ORDER BY key
sql: SELECT ts, substr(data,1,300) d FROM events WHERE type='ctlog' ORDER BY id DESC LIMIT 6
sql: SELECT COUNT(*) n FROM firms f WHERE f.status IN ('verified','contacted') AND f.domain IS NOT NULL AND NOT EXISTS (SELECT 1 FROM firm_portals p WHERE p.firm_id=f.id)
sql: SELECT f.status, COALESCE(f.segment,'-') seg, COUNT(*) n FROM firms f WHERE f.domain IS NOT NULL AND f.status IN ('verified','contacted','found','checking') AND NOT EXISTS (SELECT 1 FROM firm_portals p WHERE p.firm_id=f.id) GROUP BY 1,2 ORDER BY n DESC LIMIT 12
leadbot finder.ctlog --report
