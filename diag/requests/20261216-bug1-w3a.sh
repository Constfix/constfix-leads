# BUG1 post-release watch: the one 'checker error (ValueError)' after B6 - is it new? (read-only)
sql: SELECT substr(ts,1,13) hr, json_extract(data,'$.reason') r, COUNT(*) n FROM events WHERE type='rejected' AND json_extract(data,'$.reason') LIKE 'checker error%' AND ts >= '2026-12-12' GROUP BY hr, r ORDER BY hr
sql: SELECT e.id, e.ts, e.firm_id, f.name, f.domain, f.postcode, f.source, f.status, substr(e.data,1,1500) d FROM events e LEFT JOIN firms f ON f.id=e.firm_id WHERE e.type='rejected' AND json_extract(e.data,'$.reason') LIKE 'checker error%' AND e.ts >= '2026-12-16 02:28:04' ORDER BY e.id
sql: SELECT e.id, e.ts, e.type, substr(e.data,1,400) d FROM events e WHERE e.firm_id IN (SELECT firm_id FROM events WHERE type='rejected' AND json_extract(data,'$.reason') LIKE 'checker error%' AND ts >= '2026-12-16 02:28:04') ORDER BY e.id DESC LIMIT 30
sql: SELECT substr(ts,1,13) hr, COUNT(*) n FROM events WHERE type='segment_llm_error' AND ts >= '2026-12-15 12:00' GROUP BY hr ORDER BY hr
sql: SELECT substr(ts,1,13) hr, COUNT(*) n FROM events WHERE type='source_error' AND ts >= '2026-12-15 20:00' GROUP BY hr ORDER BY hr
