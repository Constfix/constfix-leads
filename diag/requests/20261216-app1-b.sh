# APP1: Ray 05:18 'changed 500 to 1000, Forms page still says 500' - how many settings saves were tried (refused ones are not in app_settings_log)
logs webapp --since 3h --tail 3000 --grep settings
logs leadbot --since 3h --tail 3000 --grep app.settings
sql: SELECT json_extract(value,'$.forms') forms_tunables, updated_at FROM tunables WHERE key='all'
sql: SELECT key, value FROM kv WHERE key IN ('forms_cap_halved_on','forms_paused','paused','emails_paused','webapp_url')
