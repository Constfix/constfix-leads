sql: SELECT date(ts) d, kind, mode, COUNT(*) n, SUM(buttons IS NOT NULL) with_buttons, SUM(done_at IS NOT NULL) acted FROM app_inbox WHERE ts >= datetime('now','-3 days') GROUP BY d, kind, mode ORDER BY d, n DESC
sql: SELECT kind, substr(title,1,30) t, COUNT(*) n, SUM(buttons IS NOT NULL) b, MIN(ts) first, MAX(ts) last FROM app_inbox WHERE ts >= datetime('now','-3 days') GROUP BY kind, t ORDER BY n DESC LIMIT 70
sql: SELECT date(ts) d, COUNT(*) n, SUM(mode='ping') ping, SUM(mode='silent') silent, SUM(mode='app') app, SUM(mode='full') full FROM app_inbox WHERE ts >= datetime('now','-4 days') GROUP BY d ORDER BY d
sql: SELECT key, value FROM app_settings WHERE key LIKE 'notify.%'
