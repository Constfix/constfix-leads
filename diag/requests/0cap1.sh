sql: SELECT key, value FROM kv WHERE key IN ('assist_on','assist_daily_max','assist_where')
sql: SELECT key, substr(value,1,200) FROM app_settings WHERE key LIKE '%captcha%' OR key LIKE '%assist%'
sql: SELECT status, channel, COUNT(*) FROM firms WHERE json_extract(form_notes,'$.captcha')=1 GROUP BY status, channel
sql: SELECT COUNT(*) FROM firms WHERE status='rejected' AND reject_reason LIKE 'no usable form without CAPTCHA, no email (form has a CAPTCHA%'
sql: SELECT ts, substr(data,1,200) FROM events WHERE type IN ('captcha_queue_closed','assist_setting','assist_requeued') ORDER BY id DESC LIMIT 15
sql: SELECT status, COUNT(*) FROM ray_queue WHERE kind='captcha_form' GROUP BY status
sql: SELECT substr(reject_reason,1,90) r, COUNT(*) FROM firms WHERE status='rejected' AND (reject_reason LIKE '%CAPTCHA%' OR reject_reason LIKE '%captcha%' OR reject_reason LIKE '%human%') GROUP BY r ORDER BY 2 DESC LIMIT 15
