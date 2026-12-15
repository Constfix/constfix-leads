# IMP2: rotation (2-week) form sends - how many done, how many due, when
version
sql: SELECT substr(sent_at,1,10) day, kind, COUNT(*) n FROM messages WHERE channel='form' AND status='sent' GROUP BY day, kind ORDER BY day DESC LIMIT 20
sql: SELECT substr(contacted_on,1,10) day, COUNT(DISTINCT domain) firms FROM contact_history WHERE channel='form' GROUP BY day ORDER BY day DESC LIMIT 20
sql: SELECT variant, COUNT(*) n FROM messages WHERE channel='form' AND kind='rotation' GROUP BY variant
