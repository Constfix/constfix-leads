sql: SELECT id, ts, firm_id, substr(data,1,300) d FROM events WHERE type IN ('stop_cleared','stop_clear_error') ORDER BY id
sql: SELECT id, category, handled FROM replies WHERE id IN (49, 50, 52)
sql: SELECT id, name, status, channel FROM firms WHERE id IN (4019, 4046, 847)
sql: SELECT kind, value, source, cleared FROM suppression WHERE value IN ('ajestateltd.com','aj estate agent ltd','joe@ajestateltd.com','yasmeenresidential.com','yasmeen residential','website@yasmeenresidential.com') ORDER BY value
sql: SELECT COUNT(*) n FROM suppression WHERE cleared IS NOT NULL
sql: SELECT key, value FROM kv WHERE key LIKE 'stop_cleared:%'
sql: SELECT key, value FROM kv WHERE key IN ('job_last:replies','job_last:poll','job_last:inbox') OR key LIKE 'job_last:repl%'
leadbot outreach_mail.send_order --report --n 40
leadbot outreach_mail.address_rules --report --examples 10 --no-mx
