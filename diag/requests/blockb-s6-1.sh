sql: SELECT key, value FROM kv WHERE key LIKE 'prospect%' ORDER BY key
sql: SELECT c.id, c.firm_id, c.email, c.first_name, c.is_generic, c.source_kind, c.published_on_own_site, c.verify_status, c.seen_at, c.dead, f.name, f.status, f.channel, f.company_no, f.checked_at FROM contacts c JOIN firms f ON f.id=c.firm_id WHERE c.source_url LIKE 'seed:prospects%' ORDER BY c.id
sql: SELECT id, firm_id, status, blocked_reason, created_at FROM messages WHERE kind='prospect' ORDER BY id
sql: SELECT id, kind, title, status, created_at FROM ray_queue WHERE kind='prospect' ORDER BY id DESC LIMIT 40
