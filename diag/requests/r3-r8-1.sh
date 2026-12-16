# R3 round 7: releases 7-9 live verification (read-only)
sql: SELECT f.id, f.domain, f.status, f.channel, (SELECT value FROM kv WHERE kv.key = 'no_contact_swept:' || f.id) AS swept FROM firms f WHERE f.id IN (687, 870, 2164, 2168, 3424, 3551, 4159, 694)
sql: SELECT COUNT(*) AS n, MIN(ts) AS first, MAX(ts) AS last FROM events WHERE type = 'channel_changed' AND ts >= '2026-12-16 18:54' AND json_extract(data,'$.to') = 'none'
sql: SELECT key, value FROM kv WHERE key IN ('job_last:recheck', 'job_last:hygiene', 'job_last:discovery', 'job_last:member_lists')
sql: SELECT COUNT(*) AS swept_total FROM kv WHERE key LIKE 'no_contact_swept:%'
leadbot outreach_mail.address_rules --report --examples 50 --no-mx
sql: SELECT COUNT(*) AS officers_cached FROM kv WHERE key LIKE 'officers:%'
sql: SELECT source, COUNT(*) AS n, MAX(created_at) AS last FROM firms WHERE source IN ('directory:tpo','directory:rics') GROUP BY source
sql: SELECT type, source, COUNT(*) AS n, MAX(ts) AS last FROM events WHERE ts >= '2026-12-16 19:12' AND (source LIKE 'directory:tpo%' OR source LIKE 'directory:rics%' OR data LIKE '%propertyombudsman%' OR data LIKE '%rics.org%') GROUP BY type, source
logs leadbot --since 20m --tail 3000 --grep tpo|TPO|rics|RICS|propertyombudsman|never read
leadbot rotation_watch --report
leadbot outreach_mail.send_order --report --n 40 --no-mx
leadbot supply --report
