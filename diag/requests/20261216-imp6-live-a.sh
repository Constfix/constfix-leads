# IMP6: first real RSH run + housing re-check on B13 (read-only)
version
leadbot finder.rsh --report
sql: SELECT type, substr(ts,1,19) t, substr(data,1,400) d FROM events WHERE source='rsh' ORDER BY id DESC LIMIT 10
sql: SELECT key, value FROM kv WHERE key IN ('job_last:rsh','job_last:supply','rsh_checked_on','rsh_last_load')
sql: SELECT COUNT(*) n FROM events WHERE type='loosened_recheck'
sql: SELECT f.id, f.name, f.status, substr(f.reject_reason,1,70) r, f.company_type, f.channel FROM events e JOIN firms f ON f.id=e.firm_id WHERE e.type='loosened_recheck' AND e.data LIKE '%housing_providers_16dec%' ORDER BY f.id
leadbot supply --loosened
