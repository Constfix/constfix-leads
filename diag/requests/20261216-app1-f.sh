# APP1: were the board's our-side form failures (wfs, fern, burstone, keystage, perfectstay) requeued already? which code is live?
sql: SELECT key, value FROM kv WHERE key IN ('requeue_fixed_ran','requeued_fixed:1326','requeued_fixed:1798','requeued_fixed:2745','requeued_fixed:3018','requeued_fixed:3086','requeued_fixed:3383','requeued_fixed:1425','form_retry:1326','form_retry:1798','form_retry:2745','form_retry:3018','form_retry:3086','form_retry:3383')
sql: SELECT ts, firm_id, substr(data,1,160) d FROM events WHERE type IN ('form_requeued_fixed','requeue_fixed_auto') AND (firm_id IN (1326,1798,2745,3018,3086,3383,1425) OR firm_id IS NULL) ORDER BY id DESC LIMIT 15
sql: SELECT ts, substr(data,1,120) d FROM events WHERE type IN ('deploy','release','version','started') ORDER BY id DESC LIMIT 5
version
