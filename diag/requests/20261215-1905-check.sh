# first SSH-free check after the updater install
version
status
uptime
sql: SELECT status, COUNT(*) n FROM messages WHERE channel='form' AND COALESCE(sent_at, created_at) >= date('now') GROUP BY status
sql: SELECT COUNT(*) n FROM firms WHERE status='verified' AND channel='form'
leadbot tools.forms_rate --hours 3
