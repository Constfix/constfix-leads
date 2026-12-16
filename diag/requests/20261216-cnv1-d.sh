# CONV1 d: more 'form unchanged' pictures + 'thank-you but nothing sent' cases + what the bot chose on 730/780
sql: SELECT m.id, f.domain, m.created_at, substr(m.blocked_reason,1,150) reason, substr(m.proof_net,1,120) net FROM messages m JOIN firms f ON f.id=m.firm_id WHERE m.channel='form' AND m.created_at>=datetime('now','-48 hours') AND (m.blocked_reason LIKE 'nothing was sent%' OR m.blocked_reason LIKE '%omething went wrong%' OR m.blocked_reason LIKE '%try again%') ORDER BY m.id DESC
sql: SELECT json_extract(e.data,'$.message_id') mid, substr(json_extract(e.data,'$.auto_answered'),1,280) auto, substr(json_extract(e.data,'$.fixes'),1,200) fixes FROM events e WHERE e.type IN ('form_failed','form_sent','form_sent_unconfirmed') AND json_extract(e.data,'$.message_id') IN (730,780,785,715,637,396,343)
sql: SELECT json_extract(e.data,'$.message_id') mid, json_extract(e.data,'$.steps') steps, json_extract(e.data,'$.secs') secs FROM events e WHERE e.type IN ('form_failed','form_sent','form_sent_unconfirmed') AND e.ts>=datetime('now','-40 minutes') ORDER BY e.id DESC LIMIT 30
shot 541
shot 483
shot 471
shot 451
shot 419
shot 412
shot 400
shot 395
shot 289
shot 256
shot 161
