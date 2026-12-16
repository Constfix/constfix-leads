# BLOCKB: AI cost + mailto routing (read-only)
leadbot ai_guard --report
sql: SELECT key, value, updated_at, by FROM app_settings WHERE key IN ('ai_cap')
sql: SELECT ts, key, old, new, by FROM app_settings_log WHERE key='ai_cap' ORDER BY id DESC LIMIT 5
sql: SELECT strftime('%Y-%m-%d %H', ts) AS h, COALESCE(note,'?') AS purpose, COUNT(*) AS calls, ROUND(SUM(cost_usd),3) AS usd, ROUND(AVG(cost_usd),5) AS avg FROM spend WHERE provider='llm' AND ts >= datetime('now','-12 hours') GROUP BY 1,2 ORDER BY 1,2
sql: SELECT date(ts) AS d, ROUND(SUM(cost_usd),2) AS usd, COUNT(*) AS calls FROM spend WHERE provider='llm' AND ts >= '2026-12-01' GROUP BY 1 ORDER BY 1
sql: SELECT type, COUNT(*) AS n FROM events WHERE ts >= datetime('now','-24 hours') AND type IN ('form_mailto_to_email','form_rerouted','form_skipped','checked','verified','rejected','segment_llm','segment_llm_error') GROUP BY type
sql: SELECT json_extract(data,'$.to') AS to_, substr(json_extract(data,'$.why'),1,60) AS why, COUNT(*) AS n FROM events WHERE ts >= datetime('now','-24 hours') AND type='form_rerouted' GROUP BY 1,2 ORDER BY 3 DESC LIMIT 15
sql: SELECT f.id, f.domain, f.channel, f.source, substr(e.data,1,160) AS d, e.ts FROM events e JOIN firms f ON f.id=e.firm_id WHERE e.ts >= datetime('now','-24 hours') AND e.type='form_rerouted' AND e.data LIKE '%email program%' ORDER BY e.id DESC LIMIT 20
sql: SELECT f.id, f.domain, f.channel, e.ts FROM events e JOIN firms f ON f.id=e.firm_id WHERE e.ts >= datetime('now','-24 hours') AND e.type='form_mailto_to_email' ORDER BY e.id DESC LIMIT 20
sql: SELECT id, domain, channel, status, form_url IS NULL AS no_form, substr(form_notes,1,200) AS notes FROM firms WHERE domain LIKE 'crestgrovelennox%'
