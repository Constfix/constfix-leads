sql: SELECT CASE WHEN blocked_reason LIKE 'no confirmation and the form is unchanged%' THEN substr(blocked_reason,1,90) WHEN blocked_reason LIKE 'their page never sent it%' THEN 'grey stayed grey, nothing sent' WHEN blocked_reason LIKE 'nothing was sent%' THEN substr(blocked_reason,1,60) WHEN blocked_reason LIKE 'the Send button stayed greyed%' THEN 'SEND GREY before click' WHEN blocked_reason LIKE 'error or validation message%' THEN 'VALIDATION ' || substr(blocked_reason,30,45) ELSE substr(COALESCE(blocked_reason,'(ok)'),1,60) END AS why, COUNT(*) n FROM messages WHERE channel='form' AND created_at >= '2026-12-15 21:00' AND status='failed' GROUP BY why ORDER BY n DESC LIMIT 60
sql: SELECT e.id, substr(e.ts,6,11) AS ts, json_extract(e.data,'$.message_id') AS mid, substr(json_extract(e.data,'$.url'),1,70) AS url, substr(json_extract(e.data,'$.detail'),1,120) AS detail, json_extract(e.data,'$.send_button') AS send, substr(json_extract(e.data,'$.fixes'),1,300) AS fixes, substr(json_extract(e.data,'$.net'),1,120) AS net, json_extract(e.data,'$.secs') AS secs, substr(json_extract(e.data,'$.auto_answered'),1,200) AS auto FROM events e WHERE e.type='form_failed' AND e.ts >= '2026-12-15 21:00' AND (json_extract(e.data,'$.detail') LIKE '%unchanged%' OR json_extract(e.data,'$.detail') LIKE 'nothing was sent%' OR json_extract(e.data,'$.detail') LIKE '%grey%' OR json_extract(e.data,'$.detail') LIKE '%Please select%' OR json_extract(e.data,'$.detail') LIKE '%did not send%' OR json_extract(e.data,'$.detail') LIKE '%validation_failed%' OR json_extract(e.data,'$.detail') LIKE '%network error%') ORDER BY e.id DESC LIMIT 70
shot 529
shot 502
shot 483
shot 526
shot 515
shot 523
shot 513
