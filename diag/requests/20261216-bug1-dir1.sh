# BUG1 supply (2): which directories still have unread public pages worth more of the 600/day page allowance (read-only)
sql: SELECT source, COUNT(*) listings, SUM(last_run IS NULL) never_read, SUM(last_run >= datetime('now','-14 days')) cooling, SUM(retired) retired, SUM(weight>0) live, SUM(found) found, SUM(verified) verified, SUM(positive) positive, MAX(last_run) last FROM keywords WHERE source LIKE 'directory:%' GROUP BY source ORDER BY found DESC
sql: SELECT substr(key,10,instr(substr(key,10),':')-1) dir, COUNT(*) profiles, SUM(value='2026-12-16') today, SUM(value='2026-12-15') yday, MIN(value) first FROM kv WHERE key LIKE 'dir_seen:%' GROUP BY dir ORDER BY profiles DESC
sql: SELECT key, substr(value,1,80) v FROM kv WHERE key LIKE 'dir_cursor:%' OR key LIKE 'dir_blocked:%' OR key LIKE 'quota:%dir%' OR key LIKE 'dir_%extra%' ORDER BY key
sql: SELECT f.source, COUNT(*) firms, SUM(date(f.created_at)='2026-12-16') today, SUM(date(f.created_at)='2026-12-15') yday, SUM(f.status IN ('verified','contacted','replied','approved')) good, SUM(f.status IN ('verified','contacted','replied','approved') AND f.channel='form' AND COALESCE(f.form_notes,'') NOT LIKE '%"captcha": true%') form_ok, SUM(f.status='rejected') rejected, SUM(f.status IN ('found','checking')) waiting FROM firms f WHERE f.source LIKE 'directory:%' GROUP BY f.source ORDER BY firms DESC
sql: SELECT substr(ts,1,10) d, type, source, COUNT(*) n FROM events WHERE type IN ('source_blocked','directory_structure') AND ts >= '2026-12-13' GROUP BY d, type, source ORDER BY d
sql: SELECT key, length(value) len, updated_at, substr(reason,1,80) r FROM tunables WHERE key LIKE 'directories%' OR key LIKE 'finder%' OR key LIKE 'sources%'
sql: SELECT value FROM tunables WHERE key='directories'
sql: SELECT key, value FROM kv WHERE key LIKE 'finder_used:directory_pages:%' OR key LIKE 'finder_used:brave:%' ORDER BY key
leadbot finder.source_score --report --days 3
