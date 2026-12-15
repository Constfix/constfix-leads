# IMP1: segment AI after release 2235 (deployed ~22:35 UTC 15 Dec)
version
sql: SELECT strftime('%H:%M', e.ts) AS t, e.type, COALESCE(json_extract(e.data,'$.segment_score'),-1) AS rule_score, substr(COALESCE(json_extract(e.data,'$.reason'),''),1,60) AS reason, substr(f.name,1,40) AS name, f.domain FROM events e JOIN firms f ON f.id=e.firm_id WHERE e.ts >= '2026-12-15 22:40:00' AND e.type IN ('verified','rejected') ORDER BY e.id DESC LIMIT 40
sql: SELECT type, COUNT(*) AS n FROM events WHERE ts >= '2026-12-15 22:40:00' GROUP BY type ORDER BY n DESC LIMIT 25
sql: SELECT note, COUNT(*) AS calls, ROUND(SUM(cost_usd),3) AS usd FROM spend WHERE provider='llm' AND ts >= '2026-12-15 22:40:00' GROUP BY note
