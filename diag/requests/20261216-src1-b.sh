# SOURCE1 b: has SafeAgent run since it was switched on (release 11:29)? job_last per find-lane job; checker throughput
sql: SELECT key, value FROM kv WHERE key IN ('job_last:safeagent','job_last:rsh','job_last:ico','job_last:discovery','job_last:member_lists','job_last:portal_users','job_last:big_managers','job_last:supply','job_last:rewatch','job_last:new_companies','safeagent_sweep','safeagent_blocked_until')
sql: SELECT ts, type, substr(data,1,300) d FROM events WHERE type IN ('safeagent_run','safeagent_crawl') OR (type='source_error' AND source='safeagent') ORDER BY id DESC LIMIT 6
sql: SELECT ts, substr(data,1,200) d FROM events WHERE type='tunable_change' ORDER BY id DESC LIMIT 3
sql: SELECT strftime('%H', ts) h, SUM(type='verified') ver, SUM(type='rejected') rej, SUM(type='verified' AND json_extract(data,'$.channel')='form') form FROM events WHERE type IN ('verified','rejected') AND source='checker' AND ts >= datetime('now','-6 hours') GROUP BY h ORDER BY h
sql: SELECT COUNT(*) waiting FROM firms WHERE status IN ('found','checking')
leadbot finder.safeagent --report
