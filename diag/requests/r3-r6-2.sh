# R3 round 5: director rule detail + watch complaint check (read-only)
leadbot outreach_mail.address_rules --report --examples 50 --no-mx
sql: SELECT COUNT(*) AS officers_cached FROM kv WHERE key LIKE 'officers:%'
sql: SELECT c.email, f.id, f.name, f.company_no, (SELECT COUNT(*) FROM kv WHERE kv.key = 'officers:' || f.company_no) AS cached FROM contacts c JOIN firms f ON f.id = c.firm_id WHERE c.email LIKE 'gideapark@%' OR c.email LIKE 'wendover@%' OR c.email LIKE 'blackstock@%' OR c.email LIKE 'connect@%' OR c.email LIKE 'victoria@%'
sql: SELECT reason, source, COUNT(*) AS n FROM suppression WHERE created_at >= '2026-12-15' AND created_at < '2026-12-16' GROUP BY reason, source ORDER BY n DESC
sql: SELECT type, COUNT(*) AS n FROM events WHERE ts >= '2026-12-15' AND ts < '2026-12-16' AND (type LIKE '%complain%' OR type LIKE '%opt_out%' OR type LIKE '%stop%') GROUP BY type
sql: SELECT category, COUNT(*) AS n FROM replies WHERE received_at >= '2026-12-15' AND received_at < '2026-12-16' GROUP BY category
