# R3 round 7: TPO/RICS longer window + watch (read-only)
sql: SELECT source, COUNT(*) AS n, MAX(created_at) AS last FROM firms WHERE source IN ('directory:tpo','directory:rics') GROUP BY source
sql: SELECT type, source, COUNT(*) AS n, MAX(ts) AS last FROM events WHERE ts >= '2026-12-16 19:12' AND (source LIKE 'directory:%' OR data LIKE '%propertyombudsman%' OR data LIKE '%rics.org%') GROUP BY type, source
sql: SELECT key, value FROM kv WHERE key IN ('job_last:discovery', 'job_last:recheck', 'job_last:member_lists')
sql: SELECT source, COUNT(*) AS n FROM firms WHERE created_at >= '2026-12-16 19:12' GROUP BY source ORDER BY n DESC
logs leadbot --since 40m --tail 5000 --grep tpo|TPO|rics|RICS|propertyombudsman|never read|terms forbid
leadbot rotation_watch --report
sql: SELECT f.id, f.channel FROM firms f WHERE f.id IN (687, 870, 2164, 2168, 3424, 3551, 4159, 694) AND f.channel != 'none'
