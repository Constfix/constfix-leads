# CONV1 f: 'Please select an interest' forms; 'thank-you but nothing sent' pictures
sql: SELECT m.id, f.domain, m.mailbox, m.created_at, m.status, substr(m.blocked_reason,1,90) reason FROM messages m JOIN firms f ON f.id=m.firm_id WHERE m.channel='form' AND m.created_at>=datetime('now','-72 hours') AND m.blocked_reason LIKE '%select an interest%' ORDER BY m.id
sql: SELECT json_extract(e.data,'$.message_id') mid, substr(json_extract(e.data,'$.auto_answered'),1,250) auto, substr(json_extract(e.data,'$.fixes'),1,250) fixes FROM events e WHERE e.type='form_failed' AND json_extract(e.data,'$.detail') LIKE '%select an interest%' AND e.ts>=datetime('now','-72 hours')
sql: SELECT f.domain, substr(f.form_notes,1,280) notes FROM firms f WHERE f.id IN (SELECT m.firm_id FROM messages m WHERE m.channel='form' AND m.blocked_reason LIKE '%select an interest%' AND m.created_at>=datetime('now','-72 hours')) LIMIT 3
sql: SELECT m.id, f.domain, m.mailbox FROM messages m JOIN firms f ON f.id=m.firm_id WHERE m.id IN (736,727,703,687,624)
shot 736
shot 727
shot 703
shot 687
shot 624
