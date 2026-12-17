sql: SELECT COUNT(*) n, SUM(test) tests, SUM(CASE WHEN email_given IS NOT NULL THEN 1 ELSE 0 END) with_email, SUM(handed_off) handed, MAX(id) last_id FROM voice_calls
sql: SELECT id, test, transport, state, outcome, email_kind, CASE WHEN email_given IS NULL THEN 0 ELSE 1 END has_email, substr(started_at,1,16) st, substr(COALESCE(provider_ref,''),1,10) pref, substr(token,1,3) tk FROM voice_calls WHERE email_given IS NOT NULL ORDER BY id DESC LIMIT 10
sql: SELECT state, line, test, team_briefed, COUNT(*) n FROM call_consent GROUP BY state, line, test, team_briefed
sql: SELECT COUNT(DISTINCT c.id) consent_rows, COUNT(DISTINCT CASE WHEN f.id IS NOT NULL THEN c.id END) name_match, COUNT(DISTINCT CASE WHEN f.is_corporate=1 THEN c.id END) corp_match FROM call_consent c LEFT JOIN firms f ON lower(trim(f.name))=lower(trim(c.company)) WHERE c.test=0
sql: SELECT address, kind, state, daily_cap, reason FROM mailboxes
sql: SELECT key, value FROM kv WHERE key LIKE 'decision:%'
