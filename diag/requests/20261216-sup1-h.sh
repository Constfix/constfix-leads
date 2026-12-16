# SUPPLY1: what directory sources give per firm, and how much they have left (read-only)
sql: SELECT f.source, COUNT(*) found, SUM(f.status IN ('verified','contacted','replied')) good, SUM(f.channel='form' AND f.status IN ('verified','contacted')) form, SUM(f.status='rejected') rej, MIN(substr(f.created_at,1,13)) first, MAX(substr(f.created_at,1,13)) last FROM firms f WHERE f.source LIKE 'directory:%' GROUP BY f.source ORDER BY found DESC
sql: SELECT key, substr(value,1,100) v FROM kv WHERE key LIKE 'dir_%' AND key NOT LIKE 'dir_seen%' ORDER BY key LIMIT 40
sql: SELECT COUNT(*) n, substr(key,1,instr(key,':')) k FROM kv WHERE key LIKE 'dir%' GROUP BY k
sql: SELECT substr(created_at,1,13) hr, COUNT(*) n FROM firms WHERE source LIKE 'directory:%' AND created_at >= '2026-12-15 00:00' GROUP BY hr ORDER BY hr
sql: SELECT key, value FROM kv WHERE key LIKE 'finder_used:directory_pages:%' ORDER BY key
