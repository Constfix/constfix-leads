sql: SELECT state, COUNT(*), SUM(company IS NOT NULL AND company!=''), SUM(team_briefed), SUM(test) FROM call_consent GROUP BY state
sql: SELECT COUNT(DISTINCT c.id) FROM call_consent c JOIN firms f ON f.phones LIKE '%' || substr(c.number,2) || '%' WHERE c.line!='test'
sql: SELECT COUNT(DISTINCT c.id) FROM call_consent c JOIN firms f ON lower(trim(f.name))=lower(trim(c.company))
sql: SELECT COUNT(*), SUM(f.status='contacted'), SUM(f.fact_text IS NOT NULL), SUM(f.area IS NOT NULL), SUM(f.postcode IS NOT NULL), SUM(f.angle IS NOT NULL), SUM(f.website IS NOT NULL) FROM call_consent c JOIN firms f ON f.phones LIKE '%' || substr(c.number,2) || '%'
sql: SELECT c.id, substr(c.company,1,45), substr(c.what_they_do,1,35), c.line, c.state, c.team_briefed FROM call_consent c ORDER BY c.id LIMIT 200
sql: SELECT COUNT(*), SUM(firm_id IS NOT NULL), MAX(blocks) FROM ch_agents
sql: SELECT portal, COUNT(*) FROM firm_portals GROUP BY portal
sql: SELECT outcome, COUNT(*) FROM outcomes GROUP BY outcome
sql: SELECT kind, COUNT(*) FROM lead_outcomes GROUP BY kind
sql: SELECT name FROM sqlite_master WHERE type='table' ORDER BY name
