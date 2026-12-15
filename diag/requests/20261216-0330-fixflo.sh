# Ray 03:29: what's going on with Fixflo - live counts
leadbot finder.portal_users --report --sources
sql: SELECT portal, COUNT(*) n FROM firm_portals GROUP BY portal
sql: SELECT f.status, f.channel, COUNT(*) n FROM firms f JOIN firm_portals p ON p.firm_id=f.id WHERE p.portal='fixflo' GROUP BY f.status, f.channel ORDER BY n DESC
sql: SELECT m.status, COUNT(*) n FROM messages m JOIN firm_portals p ON p.firm_id=m.firm_id WHERE p.portal='fixflo' AND m.channel='form' GROUP BY m.status
