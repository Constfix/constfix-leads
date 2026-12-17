sql: SELECT m.sent_at, f.company, m.status, substr(m.notes,1,80) FROM messages m JOIN firms f ON f.id=m.firm_id WHERE m.channel='email' AND m.sent_at >= '2026-12-17 08:00' ORDER BY m.id
sql: SELECT ts, type, substr(data,1,200) FROM events WHERE (type LIKE 'mailbox%' OR type LIKE 'bounce%' OR type LIKE 'reply%' OR type LIKE 'send_held%' OR type LIKE '%hold%') AND ts >= '2026-12-17 07:30' ORDER BY id DESC LIMIT 30
sql: SELECT key, substr(value,1,120) FROM kv WHERE key LIKE 'decision:%'
leadbot outreach_mail.send_order --report --n 25
