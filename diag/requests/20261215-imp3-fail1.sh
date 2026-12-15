# IMP3: live failure texts for the nightly failure report design
sql: SELECT m.status, COALESCE(m.track_state,'') ts, substr(COALESCE(m.blocked_reason,''),1,160) reason, substr(COALESCE(m.proof_text,''),1,100) pt, f.domain FROM messages m JOIN firms f ON f.id=m.firm_id WHERE m.channel='form' AND m.created_at >= datetime('now','-30 hours') AND m.status IN ('failed','blocked') ORDER BY m.id DESC LIMIT 400
sql: SELECT COALESCE(track_state,'?') ts, status, COUNT(*) n FROM messages WHERE channel='form' AND created_at >= datetime('now','-30 hours') GROUP BY ts, status ORDER BY n DESC
