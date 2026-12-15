# INV2: live SPF/DKIM/DMARC/MX/blocklist results (deliverability monitor) + inbox placement of our own test emails
sql: SELECT key, substr(value,1,1500) FROM kv WHERE key IN ('deliverability_last')
sql: SELECT ts, type, substr(data,1,400) FROM events WHERE type LIKE 'placement%' OR type LIKE 'deliverability%' ORDER BY id DESC LIMIT 8
sql: SELECT key, substr(value,1,600) FROM kv WHERE key LIKE 'placement%' LIMIT 10
