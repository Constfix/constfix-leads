# morning summary for Ray (lead, 07:08 UTC)
sql: SELECT status, COALESCE(proof_level,'-') p, COUNT(*) n FROM messages WHERE channel='form' AND created_at >= '2026-12-16 00:00:00' GROUP BY 1,2 ORDER BY n DESC
sql: SELECT channel, status, COUNT(*) n FROM messages WHERE channel='email' AND created_at >= '2026-12-16 00:00:00' GROUP BY 1,2
sql: SELECT strftime('%H', ts) h, COUNT(*) n FROM events WHERE type IN ('found','firm_found') AND ts >= '2026-12-16 00:00:00' GROUP BY 1 ORDER BY 1
sql: SELECT type, COUNT(*) n FROM events WHERE ts >= '2026-12-16 00:00:00' AND type IN ('verified','rejected','reply_received','inbound_reply','reply_classified','job_failed','form_plain_retry_queued','form_minimal_retry_queued','park_recovered') GROUP BY 1
sql: SELECT COUNT(*) n FROM firms WHERE status='verified'
