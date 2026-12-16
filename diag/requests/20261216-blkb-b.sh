# BLOCKB: mailto firms left on 'none' - their contacts; segment AI errors (read-only)
sql: SELECT c.firm_id, f.domain, c.email, c.is_generic, c.source_kind, c.published_on_own_site, c.mx_ok, c.verify_status, c.dead, c.seen_at FROM contacts c JOIN firms f ON f.id=c.firm_id WHERE c.firm_id IN (1595,1345,2159,2039,3605) ORDER BY c.firm_id
sql: SELECT id, domain, channel, status, json_extract(form_notes,'$.form_url') AS fu, json_extract(form_notes,'$.composer') AS comp, json_extract(form_notes,'$.form_problem') AS prob FROM firms WHERE id IN (1595,1345,2159,2039,3605)
sql: SELECT type, substr(json_extract(data,'$.reason'),1,70) AS r, COUNT(*) FROM events WHERE firm_id IN (1595,1345,2159,2039,3605) GROUP BY 1,2 ORDER BY 3 DESC LIMIT 20
sql: SELECT strftime('%Y-%m-%d %H', ts) AS h, substr(json_extract(data,'$.error'),1,90) AS err, COUNT(*) AS n FROM events WHERE type='segment_llm_error' AND ts >= datetime('now','-24 hours') GROUP BY 1,2 ORDER BY 1 DESC LIMIT 25
sql: SELECT strftime('%Y-%m-%d %H', ts) AS h, SUM(json_extract(data,'$.cached')=1) AS cached, SUM(json_extract(data,'$.cached')=0) AS paid, SUM(json_extract(data,'$.gated')=1) AS gated FROM events WHERE type='segment_ai' AND ts >= datetime('now','-14 hours') GROUP BY 1 ORDER BY 1
sql: SELECT COUNT(*) AS n FROM firms WHERE channel='none' AND (form_notes LIKE '%"mailto": true%' OR form_notes LIKE '%"mailto_form": true%')
