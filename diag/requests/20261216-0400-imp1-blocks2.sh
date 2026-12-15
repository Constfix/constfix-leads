# IMP1: block-manager form sends (for INV1 evidence)
sql: SELECT m.id, substr(m.created_at,1,16) AS at, substr(f.name,1,35) AS firm, f.domain, f.form_url, m.status, m.proof_level, substr(COALESCE(m.blocked_reason,''),1,100) AS why, substr(COALESCE(m.proof_text,''),1,70) AS proof, m.full_shot_path FROM messages m JOIN firms f ON f.id=m.firm_id WHERE m.channel='form' AND (f.firm_type LIKE 'managing agent (%' OR f.firm_type LIKE '%block%' OR lower(f.name) LIKE '%block%' OR lower(f.name) LIKE '%estate management%') ORDER BY m.id DESC LIMIT 40
sql: SELECT key, label, blocks FROM ch_agents WHERE state='done' AND firm_id IS NULL AND blocks >= 5 ORDER BY blocks DESC LIMIT 60
sql: SELECT type, COUNT(*) AS n FROM events WHERE source='ch_agents' OR type LIKE 'agent%' GROUP BY type
