# BUG1 post-release watch #5: supply after B6/B7 - is the finder still finding firms? (read-only)
sql: SELECT substr(ts,1,13) hr, type, COUNT(*) n FROM events WHERE type IN ('found','dup','discovery_run','ch_run','ch_bulk_run','check_requeued','segment_record_requeued','area_requeued','yield_quota','supply') AND ts >= '2026-12-15 22:00' GROUP BY hr, type ORDER BY hr, type
sql: SELECT ts, source, substr(data,1,350) d FROM events WHERE type IN ('discovery_run','ch_bulk_run','yield_quota','supply') AND ts >= '2026-12-16 01:30:00' ORDER BY id DESC LIMIT 24
sql: SELECT status, COUNT(*) n FROM firms GROUP BY status ORDER BY n DESC
sql: SELECT e.id, e.ts, e.firm_id, f.name, f.domain, f.website FROM events e LEFT JOIN firms f ON f.id=e.firm_id WHERE e.type='rejected' AND json_extract(e.data,'$.reason') LIKE 'site isn''t in English%' ORDER BY e.id DESC LIMIT 5
sql: SELECT key, substr(value,1,160) v FROM kv WHERE key LIKE 'finder%' OR key LIKE 'discovery%' OR key LIKE 'supply%' OR key LIKE 'yield%' OR key LIKE 'ch_bulk%' ORDER BY key LIMIT 40
leadbot supply --report
