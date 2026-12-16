# R3 round 4: release 5 at about T+1 h (read-only)
leadbot finder.claude_search --report
sql: SELECT type, COUNT(*) AS n, MAX(ts) AS last, substr(MAX(data),1,250) AS sample FROM events WHERE type LIKE 'claude_search%' GROUP BY type
sql: SELECT status, channel, COUNT(*) AS n FROM firms WHERE source = 'claude_ws' GROUP BY status, channel
sql: SELECT reject_reason, COUNT(*) AS n FROM firms WHERE source = 'claude_ws' AND status = 'rejected' GROUP BY reject_reason ORDER BY n DESC
sql: SELECT strftime('%H', m.created_at) AS h, m.kind, m.status, COUNT(*) AS n, SUM(COALESCE(m.personal_line,0)) AS with_line, SUM((SELECT MAX(a.blocks) FROM ch_agents a WHERE a.firm_id = m.firm_id) >= 3) AS eligible_3plus FROM messages m WHERE m.created_at >= '2026-12-16 17:21' GROUP BY h, m.kind, m.status ORDER BY h
sql: SELECT COUNT(*) AS n FROM firms WHERE status IN ('verified','contacted') AND channel = 'email' AND updated_at >= '2026-12-16 17:21' AND json_valid(form_notes) AND (COALESCE(json_extract(form_notes,'$.no_solicitation'),0) != 0 OR COALESCE(json_extract(form_notes,'$.browser_blocked'),0) != 0 OR COALESCE(json_extract(form_notes,'$.blocked'),0) != 0 OR json_extract(form_notes,'$.form_problem') LIKE '%firewall%' OR json_extract(form_notes,'$.form_problem') LIKE '%broken%')
sql: SELECT json_extract(data,'$.to') AS to_channel, substr(json_extract(data,'$.why'),1,60) AS why, COUNT(*) AS n FROM events WHERE type IN ('form_rerouted','form_filtered') AND ts >= '2026-12-16 17:21' GROUP BY 1, 2
sql: SELECT category, COUNT(*) AS n FROM replies WHERE received_at >= '2026-12-16 17:21' GROUP BY category
sql: SELECT id, kind, substr(title,1,70) AS title, substr(ts,1,16) AS at FROM app_inbox WHERE ts >= '2026-12-16 17:21' ORDER BY id DESC LIMIT 10
leadbot supply --report
logs leadbot --since 70m --tail 600 --grep claude search|web search|claude_search|Traceback|ERROR
