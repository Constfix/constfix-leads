sql: SELECT channel, kind, status, count(*) FROM messages GROUP BY 1, 2, 3 ORDER BY 4 DESC LIMIT 20
sql: SELECT r.category, m.channel, m.kind, count(*) FROM replies r LEFT JOIN messages m ON m.id = r.message_id GROUP BY 1, 2, 3 ORDER BY 4 DESC LIMIT 25
sql: SELECT n, count(*) FROM (SELECT firm_id, count(*) AS n FROM messages WHERE status IN ('sent', 'sending') OR (channel = 'form' AND status = 'failed' AND sent_at IS NOT NULL) GROUP BY 1) GROUP BY n
sql: SELECT m.channel, m.kind, count(DISTINCT m.firm_id) FROM messages m JOIN firms f ON f.id = m.firm_id WHERE m.sent_at IS NOT NULL AND EXISTS (SELECT 1 FROM contact_history h WHERE h.domain = f.domain AND h.source NOT LIKE 'forms_used:worked_not_sent%') GROUP BY 1, 2
sql: SELECT r.category, count(*) FROM replies r JOIN firms f ON f.id = r.firm_id WHERE EXISTS (SELECT 1 FROM contact_history h WHERE h.domain = f.domain AND h.source NOT LIKE 'forms_used:worked_not_sent%') GROUP BY 1
sql: SELECT kind, source, count(*) FROM suppression GROUP BY 1, 2 ORDER BY 3 DESC LIMIT 15
sql: SELECT source, count(*), sum(replied) FROM contact_history GROUP BY 1 ORDER BY 2 DESC LIMIT 15
sql: SELECT segment, count(*) AS n, sum(status IN ('verified', 'contacted', 'replied')) AS ok, sum(channel = 'form' AND status IN ('verified', 'contacted', 'replied')) AS form FROM firms GROUP BY 1 ORDER BY 2 DESC
sql: SELECT firm_type, count(*) AS n, sum(status IN ('verified', 'contacted', 'replied')) AS ok, sum(channel = 'form' AND status IN ('verified', 'contacted', 'replied')) AS form FROM firms WHERE firm_type IS NOT NULL GROUP BY 1 HAVING n >= 8 ORDER BY 2 DESC LIMIT 45
sql: SELECT reject_reason, count(*) FROM firms WHERE reject_reason LIKE '%switched off%' OR reject_reason LIKE '%care home%' OR reject_reason LIKE '%school%' OR reject_reason LIKE '%public%' OR reject_reason LIKE '%large housing%' GROUP BY 1 ORDER BY 2 DESC LIMIT 15
sql: SELECT CASE WHEN substr(postcode, 2, 1) GLOB '[0-9]' THEN substr(postcode, 1, 1) ELSE substr(postcode, 1, 2) END AS pa, count(*) FROM firms WHERE reject_reason LIKE 'outside area%' AND postcode IS NOT NULL GROUP BY 1 ORDER BY 2 DESC LIMIT 30
sql: SELECT CASE WHEN substr(postcode, 2, 1) GLOB '[0-9]' THEN substr(postcode, 1, 1) ELSE substr(postcode, 1, 2) END AS pa, count(*), sum(channel = 'form') FROM firms WHERE status IN ('verified', 'contacted', 'replied') AND postcode IS NOT NULL GROUP BY 1 ORDER BY 2 DESC LIMIT 40
sql: SELECT reason, count(*) FROM suppression WHERE created_at >= '2026-12-14' GROUP BY 1 ORDER BY 2 DESC LIMIT 10
