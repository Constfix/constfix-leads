sql: SELECT ts, type, substr(json_extract(data,'$.why'),1,80) FROM events WHERE type IN ('voice_reply_filtered') AND json_extract(data,'$.call')=18 ORDER BY id
