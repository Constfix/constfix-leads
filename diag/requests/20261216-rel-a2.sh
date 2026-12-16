# RELIABILITY: forms KeyError x3 / check ImportError x2 on 15 Dec - what ran and what was deployed then
sql: SELECT id, ts, substr(data,1,200) d FROM events WHERE type='job_failed' AND ts >= '2026-12-15 00:00:00' ORDER BY id
sql: SELECT type, ts, substr(data,1,160) d FROM events WHERE ts >= '2026-12-15 12:50:00' AND ts <= '2026-12-15 17:00:00' AND (type LIKE '%releas%' OR type LIKE '%pdat%' OR type LIKE '%deplo%' OR type LIKE '%start%' OR type LIKE '%version%' OR type LIKE '%restar%' OR type='job_failed') ORDER BY id LIMIT 60
sql: SELECT type, ts, substr(data,1,160) d FROM events WHERE (ts BETWEEN '2026-12-15 13:05:00' AND '2026-12-15 13:09:00' OR ts BETWEEN '2026-12-15 14:36:00' AND '2026-12-15 14:40:00' OR ts BETWEEN '2026-12-15 16:42:00' AND '2026-12-15 16:46:00') AND source='forms' ORDER BY id LIMIT 60
sql: SELECT type, COUNT(*) n, MIN(ts) first, MAX(ts) last FROM events WHERE ts >= '2026-12-15 12:00:00' AND ts <= '2026-12-15 17:30:00' AND type NOT IN ('found','checked','form_sent','verified','rejected') GROUP BY type ORDER BY n DESC LIMIT 60
logs leadbot --since 14h --tail 300 --grep job forms failed|KeyError|ImportError|Traceback
