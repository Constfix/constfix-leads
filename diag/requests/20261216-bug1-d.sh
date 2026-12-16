# BUG1: details of every send that may have booked / requested something real
sql: SELECT m.id, f.name, f.domain, f.website, m.status, m.proof_level pl, m.sent_at, m.created_at, substr(m.mailbox,1,120) form_url, substr(m.proof_text,1,160) ptext, substr(m.blocked_reason,1,120) reason FROM messages m JOIN firms f ON f.id=m.firm_id WHERE m.id IN (327,294,468,595,210,413,460,509,469,277,441,171,528,517,289,291,473,253,202,400) ORDER BY m.id
sql: SELECT json_extract(e.data,'$.message_id') mid, e.type, e.ts, substr(json_extract(e.data,'$.auto_answered'),1,300) aa, substr(json_extract(e.data,'$.fixes'),1,200) fixes, json_extract(e.data,'$.send_button.text') btn FROM events e WHERE e.type IN ('form_sent','form_sent_unconfirmed','form_failed') AND json_extract(e.data,'$.message_id') IN (327,294,468,595,210,413,460,509,469,277,441,171,528,517,289,291,473,253,202,400) ORDER BY e.id
sql: SELECT e.id, json_extract(e.data,'$.message_id') mid, f.domain, substr(json_extract(e.data,'$.fixes'),1,260) fx FROM events e LEFT JOIN firms f ON f.id=e.firm_id WHERE e.type IN ('form_sent','form_sent_unconfirmed') AND (lower(json_extract(e.data,'$.fixes')) GLOB '*date*' OR lower(json_extract(e.data,'$.fixes')) GLOB '*time*' OR lower(json_extract(e.data,'$.fixes')) GLOB '*slot*' OR lower(json_extract(e.data,'$.fixes')) GLOB '*valuation*' OR lower(json_extract(e.data,'$.fixes')) GLOB '*viewing*' OR lower(json_extract(e.data,'$.fixes')) GLOB '*appointment*') ORDER BY e.id
sql: SELECT r.id, r.message_id mid, r.received_at, r.subject, substr(r.snippet,1,600) snip FROM replies r WHERE r.id IN (16,19,21,24,23)
sql: SELECT json_extract(e.data,'$.message_id') mid, f.domain, e.type, substr(json_extract(e.data,'$.auto_answered'),1,300) aa FROM events e LEFT JOIN firms f ON f.id=e.firm_id WHERE e.type IN ('form_sent','form_sent_unconfirmed') AND json_extract(e.data,'$.auto_answered') IS NOT NULL AND json_extract(e.data,'$.auto_answered') NOT IN ('[]','') ORDER BY e.id
shot 294
shot 468
shot 595
shot 210
shot 413
shot 460
shot 469
shot 277
shot 171
shot 327
shot 253
shot 202
