sql: SELECT first_name_was, COUNT(*) n FROM contacts WHERE first_name_was IS NOT NULL GROUP BY first_name_was ORDER BY n DESC, first_name_was LIMIT 200
sql: SELECT ts, data FROM events WHERE type='contact_names_run' ORDER BY id DESC LIMIT 3
sql: SELECT key, value FROM kv WHERE key LIKE 'job_last:contact%'
