version
leadbot golive_check
sql: SELECT address, kind, state, first_send_on, daily_cap, healthy_streak, stopped_until, reason FROM mailboxes
sql: SELECT mailbox, result, sent_at, checked_at FROM placement_tests WHERE sent_at >= date('now') ORDER BY id DESC LIMIT 8
sql: SELECT key, substr(value,1,300) AS v FROM kv WHERE key IN ('paused','emails_paused','sales_cold_stopped') OR key LIKE 'dns:%' OR key LIKE 'mbx_rolled%'
sql: SELECT type, substr(ts,12,5) AS at, source, substr(data,1,250) AS data FROM events WHERE ts >= date('now') AND type IN ('mailbox_stopped','job_failed','email_sent','deliverability','email_health') ORDER BY id DESC LIMIT 20
sql: SELECT day, mailbox, sent, bounces, spam_blocks, complaints, optouts, replies FROM health_daily ORDER BY day DESC LIMIT 3
sql: SELECT COUNT(*) AS sends_7d, SUM(status='bounced') AS bounced_7d FROM messages WHERE channel='email' AND sent_at >= datetime('now','-7 days')
sql: SELECT day, SUM(sent) AS sent, SUM(bounces) AS bounces FROM health_daily WHERE day >= date('now','-7 days') GROUP BY day ORDER BY day
sql: SELECT key, substr(value,1,200) AS v FROM app_settings WHERE key IN ('emails_paused','paused','email_window','big_manager_blocks','cold_per_weekday')
sql: SELECT type, substr(ts,12,5) AS at, substr(data,1,200) AS data FROM events WHERE ts >= date('now') AND type IN ('email_held','placement_test','dns_auth','blocklist_check','health_check') ORDER BY id DESC LIMIT 15
leadbot outreach_mail.send_order --report --n 40 --left 10
