# agent6 weird-lead audit (false accepts): recent verified/contacted firms
sql: SELECT f.id, f.name, f.domain, f.source, f.segment, substr(COALESCE(f.firm_type,''),1,40) ft, f.status, f.channel, f.score, substr(f.updated_at,1,16) upd FROM firms f WHERE f.status IN ('verified','contacted') AND f.updated_at >= datetime('now','-2 days') ORDER BY f.updated_at DESC LIMIT 150
sql: SELECT f.segment, substr(COALESCE(f.firm_type,''),1,40) ft, COUNT(*) n FROM firms f WHERE f.status IN ('verified','contacted') AND f.updated_at >= datetime('now','-3 days') GROUP BY f.segment, ft ORDER BY n DESC LIMIT 40
sql: SELECT f.source, COUNT(*) n FROM firms f WHERE f.status IN ('verified','contacted') AND f.updated_at >= datetime('now','-3 days') GROUP BY f.source ORDER BY n DESC LIMIT 20
