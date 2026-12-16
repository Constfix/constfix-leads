leadbot supply --report
leadbot finder.new_blocks --report
leadbot finder.rewatch --report
leadbot checker.recover --report
leadbot forms.refind --report
sql: SELECT key, value FROM kv WHERE key LIKE 'finder_used:%' AND key >= 'finder_used:' ORDER BY substr(key, -10) DESC, key LIMIT 30
sql: SELECT substr(key, 10, instr(substr(key, 10), ':') - 1) AS dir, value AS day, count(*) FROM kv WHERE key LIKE 'dir_seen:%' AND value >= '2026-12-14' GROUP BY 1, 2 ORDER BY 2 DESC, 3 DESC LIMIT 30
sql: SELECT key, value FROM kv WHERE key LIKE 'dir_cursor:%' OR key LIKE 'dir_blocked:%' OR key = 'new_companies_last' OR key LIKE 'ctlog%' LIMIT 30
sql: SELECT substr(created_at, 1, 13) AS hour_utc, count(*) AS found, sum(channel = 'form') AS form, sum(status IN ('verified', 'contacted', 'replied')) AS ok FROM firms WHERE created_at >= datetime('now', '-30 hours') GROUP BY 1 ORDER BY 1 DESC LIMIT 30
sql: SELECT status, channel, count(*) FROM firms GROUP BY 1, 2 ORDER BY 3 DESC LIMIT 20
sql: SELECT reject_reason, count(*) FROM firms WHERE status = 'rejected' GROUP BY 1 ORDER BY 2 DESC LIMIT 30
sql: SELECT sic, state, count(*), sum(site IS NOT NULL), sum(skipped IS NOT NULL), max(incorporated) FROM ch_bulk GROUP BY 1, 2 ORDER BY 3 DESC LIMIT 30
sql: SELECT substr(incorporated, 1, 7) AS mon, count(*), sum(site IS NOT NULL) FROM ch_bulk WHERE incorporated >= '2026-06-01' GROUP BY 1 ORDER BY 1 DESC
sql: SELECT substr(found_at, 1, 10) AS d, count(*), sum(agent_key IS NOT NULL) FROM new_blocks GROUP BY 1 ORDER BY 1 DESC LIMIT 10
sql: SELECT type, count(*) FROM events WHERE ts >= datetime('now', '-1 day') GROUP BY 1 ORDER BY 2 DESC LIMIT 30
sql: SELECT channel, count(*), sum(form_url IS NOT NULL), sum(company_no IS NOT NULL) FROM firms WHERE status = 'verified' GROUP BY 1
