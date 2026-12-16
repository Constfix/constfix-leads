sql: SELECT ts, substr(data,1,200) FROM events WHERE type='ch_bulk_run' ORDER BY id DESC LIMIT 5
sql: SELECT ts, source, substr(data,1,250) FROM events WHERE type='source_error' AND source LIKE 'ch_bulk%' ORDER BY id DESC LIMIT 5
sql: SELECT ts, substr(data,1,200) FROM events WHERE type='ch_relook_run' ORDER BY id DESC LIMIT 3
logs leadbot --since 30m --grep legal|relook|ch_bulk
