leadbot supply --report
sql: SELECT substr(ts,1,16) t, type, substr(data,1,180) d FROM events WHERE type IN ('forms_run','form_sent','form_failed','form_sent_unconfirmed','job_failed','started') AND ts >= datetime('now','-90 minutes') ORDER BY ts DESC LIMIT 20
sql: SELECT type, COUNT(*) n, MAX(ts) last FROM events WHERE ts >= datetime('now','-1 hour') GROUP BY type ORDER BY n DESC LIMIT 30
sql: SELECT status, channel, COUNT(*) n FROM firms WHERE updated_at >= datetime('now','-2 hours') GROUP BY status, channel ORDER BY n DESC LIMIT 15
