sql: SELECT key, value FROM kv WHERE key LIKE 'decision:%' ORDER BY key
sql: SELECT key, substr(value,1,3500) FROM kv WHERE key IN ('company_profile','company_profile_skipped')
sql: SELECT substr(key,1,instr(key||':',':')-1) p, COUNT(*) n FROM kv GROUP BY p ORDER BY n DESC LIMIT 60
sql: SELECT type, COUNT(*) n, MIN(ts), MAX(ts) FROM events WHERE type IN ('decision_answered','outcome','assist_prompt','registration_done_by_ray','not_a_fit','telegram_owner_set','unapproved') GROUP BY type
sql: SELECT id, ts, substr(data,1,300) FROM events WHERE type='decision_answered' ORDER BY id DESC LIMIT 30
sql: SELECT kind, COUNT(*) n, MIN(ts), MAX(ts) FROM app_inbox GROUP BY kind ORDER BY n DESC
