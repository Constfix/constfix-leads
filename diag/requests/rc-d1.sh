sql: SELECT status, channel, count(*) FROM firms GROUP BY status, channel ORDER BY 3 DESC
sql: SELECT substr(reject_reason,1,60) r, count(*) n FROM firms WHERE status='rejected' GROUP BY r ORDER BY n DESC LIMIT 60
sql: SELECT channel, substr(coalesce(form_notes,''),1,90) n2, count(*) n FROM firms WHERE status='verified' AND channel IN ('email','none') GROUP BY channel, n2 ORDER BY n DESC LIMIT 60
sql: SELECT channel, (SELECT group_concat(key) FROM json_each(CASE WHEN json_valid(form_notes) THEN form_notes ELSE '{}' END)) k, count(*) n FROM firms WHERE status='verified' AND channel IN ('email','none') GROUP BY channel, k ORDER BY n DESC LIMIT 60
sql: SELECT channel, form_url IS NOT NULL AND form_url<>'' has_url, count(*) FROM firms WHERE status='verified' AND channel IN ('email','none') GROUP BY 1,2
sql: SELECT name FROM sqlite_master WHERE type='table' ORDER BY name
