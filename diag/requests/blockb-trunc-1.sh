sql: SELECT c.id, c.email, c.source_url, c.source_kind, c.verify_status, c.dead, c.mx_ok, c.published_on_own_site, c.created_at FROM contacts c WHERE c.firm_id=3959
sql: SELECT id, name, domain, website, status, channel, updated_at FROM firms WHERE id=3959
sql: SELECT id, type, source, substr(data,1,600) d, created_at FROM events WHERE firm_id=3959 ORDER BY id DESC LIMIT 15
sql: SELECT id, channel, kind, status, mailbox, sent_at, contact_id FROM messages WHERE firm_id=3959
sql: SELECT source_kind, COUNT(*) n FROM contacts WHERE dead=0 GROUP BY source_kind
