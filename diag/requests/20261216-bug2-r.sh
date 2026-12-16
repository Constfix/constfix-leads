shot 664
shot 624
shot 502
sql: SELECT firm_id, substr(ts,1,16) AS at, type, json_extract(data,'$.detail') AS detail FROM events WHERE type IN ('form_sent','form_failed','form_unconfirmed') AND ts >= '2026-12-15 17:00' AND (data LIKE '%"label": "Message%our office address%' OR data LIKE '%"label": "How can we help%our office%' OR data LIKE '%"label": "Your message%our office%' OR data LIKE '%"label": "Enquiry%our office%' OR data LIKE '%"label": "Comments%our office%' OR data LIKE '%"label": "MESSAGE%our office%') LIMIT 20
sql: SELECT f.id, j.value FROM firms f, json_each(json_extract(f.form_notes,'$.fields')) j WHERE f.id = 3383
sql: SELECT substr(ts,1,13) AS hour, SUM(json_extract(data,'$.detail') LIKE '%HTTP 500%') AS http500, COUNT(*) AS failed FROM events WHERE type='form_failed' AND ts >= '2026-12-15 12:00' GROUP BY 1 ORDER BY 1
sql: SELECT COUNT(*) AS n, SUM(data LIKE '%user.email%') AS user_email, SUM(data LIKE '%app didn_t receive%' OR data LIKE '%app didn''t receive%') AS app_retyped FROM events WHERE type='form_failed' AND ts >= '2026-12-15 12:00'
sql: SELECT firm_id, substr(ts,1,16) AS at, substr(json_extract(data,'$.detail'),1,160) AS detail FROM events WHERE type='form_failed' AND ts >= '2026-12-15 12:00' AND (data LIKE '%is required''%' OR data LIKE '%is required%"net"%') ORDER BY id DESC LIMIT 20
