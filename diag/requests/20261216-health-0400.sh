# overnight health check (lead, ~04:00 UTC)
sql: SELECT ts, substr(data,1,200) d FROM events WHERE type='job_failed' AND ts >= datetime('now','-2 hours') ORDER BY id DESC LIMIT 10
sql: SELECT strftime('%H', created_at) h, status, COALESCE(proof_level,'-') p, COUNT(*) n FROM messages WHERE channel='form' AND created_at >= datetime('now','-3 hours') GROUP BY 1,2,3 ORDER BY 1
sql: SELECT strftime('%H', ts) h, COUNT(*) n FROM events WHERE type IN ('found','firm_found') AND ts >= datetime('now','-4 hours') GROUP BY 1 ORDER BY 1
sql: SELECT status, channel, COUNT(*) n FROM firms WHERE status IN ('verified','checking','found') GROUP BY 1,2 ORDER BY n DESC LIMIT 12
sql: SELECT type, COUNT(*) n FROM events WHERE ts >= datetime('now','-1 hours') AND type IN ('rejected','verified','form_sent','form_failed','form_plain_retry_queued','rejudge_drop','captcha_queue_closed','form_by_hand_closed') GROUP BY 1
