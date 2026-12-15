# IMP1: why 'no target segment fit' (631 in 2 days) - page counts, rule scores, AI spend by day/purpose
sql: SELECT json_array_length(json_extract(e.data,'$.pages')) AS pages, COALESCE(json_extract(e.data,'$.segment_score'),-1) AS seg_score, COUNT(*) AS n FROM events e WHERE e.type='rejected' AND e.ts >= datetime('now','-2 days') AND json_extract(e.data,'$.reason') LIKE 'no target segment%' GROUP BY pages, seg_score ORDER BY n DESC LIMIT 30
sql: SELECT date(ts) AS day, note, COUNT(*) AS calls, ROUND(SUM(cost_usd),2) AS usd FROM spend WHERE provider='llm' AND ts >= '2026-12-01' GROUP BY day, note ORDER BY day, note
sql: SELECT ROUND(SUM(cost_usd),2) AS month_usd, COUNT(*) AS calls FROM spend WHERE provider='llm' AND ts >= '2026-12-01'
sql: SELECT type, COUNT(*) AS n FROM events WHERE ts >= datetime('now','-2 days') AND (type LIKE '%llm%' OR type LIKE '%segment%' OR type LIKE '%cap%') GROUP BY type ORDER BY n DESC
sql: SELECT date(f.checked_at) AS day, SUM(f.reject_reason LIKE 'no target segment%') AS no_segment, COUNT(*) AS checked FROM firms f WHERE f.checked_at >= '2026-12-10' GROUP BY day ORDER BY day
