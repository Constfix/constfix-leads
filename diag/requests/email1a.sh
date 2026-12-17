sql: SELECT ts, type, substr(data,1,300) FROM events WHERE type IN ('mailbox_restarted','mailbox_stopped','mailbox_paused','placement_test','spam_stop') ORDER BY id DESC LIMIT 12
sql: SELECT ts, substr(data,1,300) FROM events WHERE type='rejudge' ORDER BY id DESC LIMIT 6
sql: SELECT COUNT(*) total, SUM(CASE WHEN k.key IS NULL THEN 1 ELSE 0 END) not_yet FROM firms f LEFT JOIN kv k ON k.key = 'rejudge:3:' || f.id WHERE f.status='verified'
sql: SELECT f.channel, COUNT(*) n, SUM(CASE WHEN k.key IS NULL THEN 1 ELSE 0 END) not_yet FROM firms f LEFT JOIN kv k ON k.key = 'rejudge:3:' || f.id WHERE f.status='verified' GROUP BY f.channel
leadbot outreach_mail.send_order --report --n 20
leadbot outreach_mail.address_rules --report --examples 5 --no-mx
