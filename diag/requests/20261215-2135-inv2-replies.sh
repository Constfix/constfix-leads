# INV2 (email deliverability): reply reader evidence for 15 Dec form acks + the stayzenpm human reply
sql: SELECT id, firm_id, message_id, mailbox, from_addr, substr(subject,1,60) subj, category, handled, received_at FROM replies WHERE received_at >= '2026-12-15' OR id > (SELECT MAX(id)-40 FROM replies) ORDER BY id
sql: SELECT ts, type, firm_id, source, substr(data,1,200) d FROM events WHERE ts >= '2026-12-15 14:00' AND type IN ('reply_matched','reply_error','imap_error','form_confirmed_email','ray_inbox','ray_inbox_error','warm_on_reply_error') ORDER BY id
sql: SELECT m.id, m.firm_id, m.channel, m.kind, m.status, m.sent_at, m.proof_level, substr(COALESCE(m.proof_net,''),1,120) net, f.domain, f.status fstatus FROM messages m JOIN firms f ON f.id=m.firm_id WHERE f.domain IN ('stayzenpm.co.uk','mostynmanagement.co.uk','royalparks.org.uk','houseofhavre.com') ORDER BY m.id
sql: SELECT key, value FROM kv WHERE key LIKE 'imap_uid:%' OR key LIKE 'ray_inbox:%' OR key LIKE 'imap_fail:%' OR key LIKE 'reply_skip%'
sql: SELECT proof_level, COUNT(*) n FROM messages WHERE channel='form' AND status='sent' AND sent_at >= '2026-12-15' GROUP BY proof_level
sql: SELECT substr(sent_at,1,10) day, COUNT(*) n FROM messages WHERE channel='form' AND status IN ('sent','dry_run') GROUP BY day ORDER BY day
sql: SELECT contacted_on, channel, source, COUNT(*) n FROM contact_history WHERE contacted_on >= '2026-12-08' GROUP BY contacted_on, channel, source ORDER BY contacted_on
