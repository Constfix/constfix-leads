# INV4: every HTTP 4xx form failure 14-15 Dec (Ray 01:30: Fast To Let LiteSpeed 403) - list, events, bodies, shots
sql: SELECT m.id, m.created_at, f.domain, f.form_url, m.status, substr(COALESCE(m.blocked_reason,''),1,160) why, substr(COALESCE(m.proof_net,''),1,200) net, substr(COALESCE(m.proof_text,''),1,140) pt FROM messages m JOIN firms f ON f.id=m.firm_id WHERE m.channel='form' AND m.created_at >= '2026-12-14' AND ((COALESCE(m.blocked_reason,'')||COALESCE(m.proof_net,'')||COALESCE(m.proof_text,'')) LIKE '%HTTP 4%' OR f.name LIKE '%FAST TO LET%' OR f.domain LIKE '%fasttolet%') ORDER BY m.id
sql: SELECT e.id, e.ts, e.type, e.firm_id, substr(e.data,1,900) d FROM events e WHERE e.type IN ('form_failed','form_sent','form_sent_unconfirmed','form_error') AND e.ts >= '2026-12-14' AND (e.data LIKE '%HTTP 4%' OR e.firm_id IN (SELECT id FROM firms WHERE domain LIKE '%fasttolet%')) ORDER BY e.id
sql: SELECT m.id, f.domain, length(m.body) n, m.body FROM messages m JOIN firms f ON f.id=m.firm_id WHERE m.channel='form' AND m.created_at >= '2026-12-14' AND ((COALESCE(m.blocked_reason,'')||COALESCE(m.proof_net,'')) LIKE '%HTTP 403%' OR f.domain LIKE '%fasttolet%') ORDER BY m.id
sql: SELECT f.domain, f.form_url, substr(f.form_notes,1,600) notes FROM firms f WHERE f.domain LIKE '%fasttolet%' OR f.domain IN ('nestlet.co.uk','provantagepropertysolutions.com','apmdltd.co.uk','amksafetyconsultancy.co.uk','wrenmoreestates.co.uk')
shot 183
shot 167
shot 159
shot 145
shot 122
