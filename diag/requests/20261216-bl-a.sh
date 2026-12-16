# BLOCKED: what 'site unreachable or blocks bots (...)' is made of (2 days), who, and ENH1's 7 managing agents
sql: SELECT substr(reject_reason,1,70) r, COUNT(*) n FROM firms WHERE reject_reason LIKE 'site unreachable or blocks bots%' AND updated_at >= datetime('now','-2 days') GROUP BY r ORDER BY n DESC LIMIT 25
sql: SELECT source, COUNT(*) n FROM firms WHERE reject_reason = 'site unreachable or blocks bots (blocked)' AND updated_at >= datetime('now','-2 days') GROUP BY source ORDER BY n DESC
sql: SELECT COUNT(*) n FROM firms WHERE reject_reason = 'site unreachable or blocks bots (blocked)'
sql: SELECT id, name, domain, website, source, updated_at FROM firms WHERE reject_reason LIKE 'site unreachable or blocks bots%' AND (name LIKE 'GATEWAY%' OR name LIKE 'WHITE & SONS%' OR name LIKE 'WHITE AND SONS%' OR name LIKE 'AVERYS%' OR name LIKE 'CADMUS%' OR name LIKE 'EKOR%' OR name LIKE 'ASH PONSONBY%' OR name LIKE 'LEETE%') LIMIT 20
sql: SELECT id, domain, website, source FROM firms WHERE reject_reason = 'site unreachable or blocks bots (blocked)' AND updated_at >= datetime('now','-2 days') ORDER BY id DESC LIMIT 60
sql: SELECT f.domain, m.status, substr(m.blocked_reason,1,80) r, m.created_at FROM messages m JOIN firms f ON f.id=m.firm_id WHERE f.reject_reason = 'site unreachable or blocks bots (blocked)' AND m.channel='form' ORDER BY m.id DESC LIMIT 20
sql: SELECT substr(json_extract(data,'$.reason'),1,60) r, COUNT(*) n FROM events WHERE type='form_skipped' AND json_extract(data,'$.reason') LIKE 'blocked (HTTP%' AND ts >= datetime('now','-3 days') GROUP BY r ORDER BY n DESC
