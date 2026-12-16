# SOURCE1 c: member-directory page budget - pages used per day, firms + form-ready per directory per day (is 600 pages/day binding, and what does a page buy?)
sql: SELECT type, COUNT(*) n, MIN(ts) first, MAX(ts) last FROM events WHERE ts >= datetime('now','-3 days') AND (type LIKE 'directory%' OR type LIKE 'dir_%') GROUP BY type ORDER BY n DESC LIMIT 15
sql: SELECT ts, substr(data,1,400) d FROM events WHERE type='directory_run' ORDER BY id DESC LIMIT 12
sql: SELECT date(f.created_at) d, f.source, COUNT(*) found, SUM(f.channel='form') form, SUM(f.status IN ('verified','contacted','replied')) ok FROM firms f WHERE f.source LIKE 'directory:%' AND f.created_at >= datetime('now','-4 days') GROUP BY d, f.source ORDER BY d, found DESC
sql: SELECT key, substr(value,1,200) v FROM kv WHERE key LIKE '%directory_pages%' OR key LIKE 'used:%' OR key LIKE 'dir_%' OR key LIKE 'directory%' ORDER BY key LIMIT 40
