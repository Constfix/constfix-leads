sql: SELECT id, name, domain, website, status, channel, source, substr(reject_reason,1,160) AS reason, checked_at, form_url, company_no, postcode, area, firm_type, segment FROM firms WHERE id=3412
sql: SELECT id, ts, type, source, substr(data,1,1500) AS data FROM events WHERE firm_id=3412 ORDER BY id
sql: SELECT key, value FROM kv WHERE key LIKE '%3412%'
sql: SELECT id, email, source_url, source_kind, mx_ok, verify_status, dead FROM contacts WHERE firm_id=3412
sql: SELECT substr(reject_reason,1,60) AS reason, COUNT(*) n, MAX(checked_at) last FROM firms WHERE reject_reason LIKE 'checker error%' GROUP BY reason ORDER BY n DESC
sql: SELECT f.id, f.domain, f.website, f.checked_at FROM firms f WHERE f.reject_reason LIKE 'checker error (ValueError)%' ORDER BY f.checked_at DESC LIMIT 15
