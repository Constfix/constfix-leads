leadbot ai_guard --report
leadbot tools.reject_sample --reason pecr --summary --n 400 --hours 72 --ch --ch-max 150
leadbot tools.reject_sample --reason segment --summary --n 300 --hours 72
leadbot checker.area --report --days 3
sql: SELECT substr(data, 1, 220) FROM events WHERE type = 'segment_llm_error' ORDER BY id DESC LIMIT 3
sql: SELECT substr(data, 1, 220) FROM events WHERE type = 'fact_llm_error' ORDER BY id DESC LIMIT 3
sql: SELECT substr(ts, 1, 13) AS h, count(*) FROM events WHERE type = 'segment_llm_error' AND ts >= datetime('now', '-30 hours') GROUP BY 1 ORDER BY 1 DESC LIMIT 30
sql: SELECT (form_notes LIKE '%captcha%') AS cap, (form_notes LIKE '%no_solicit%') AS nosol, count(*) FROM firms WHERE status = 'verified' AND channel = 'email' AND form_url IS NOT NULL GROUP BY 1, 2
sql: SELECT substr(form_notes, 1, 260) FROM firms WHERE status = 'verified' AND channel = 'email' AND form_url IS NOT NULL AND form_notes NOT LIKE '%captcha%' ORDER BY updated_at DESC LIMIT 5
sql: SELECT substr(incorporated, 7, 4) AS yr, count(*) AS n, sum(site IS NOT NULL) AS sites FROM ch_bulk WHERE incorporated LIKE '__/__/____' GROUP BY 1 ORDER BY 1 DESC LIMIT 12
sql: SELECT substr(incorporated, 4, 2) AS mon, count(*) AS n, sum(site IS NOT NULL) AS sites FROM ch_bulk WHERE incorporated LIKE '__/__/2026' GROUP BY 1 ORDER BY 1
sql: SELECT substr(ts, 1, 10) AS d, count(*), sum(data LIKE '%"queued": 0%') FROM events WHERE type = 'new_companies' GROUP BY 1 ORDER BY 1 DESC LIMIT 5
sql: SELECT substr(data, 1, 200) FROM events WHERE type = 'new_companies' ORDER BY id DESC LIMIT 6
sql: SELECT reject_reason, count(*) FROM firms WHERE status = 'rejected' AND updated_at >= datetime('now', '-24 hours') GROUP BY 1 ORDER BY 2 DESC LIMIT 15
