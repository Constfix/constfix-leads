sql: SELECT substr(why,1,220) AS why, COUNT(*) AS n, MIN(created), MAX(created) FROM voice_brain_coach WHERE state='failed' GROUP BY substr(why,1,60) ORDER BY n DESC LIMIT 6
sql: SELECT state, COUNT(*) FROM voice_brain_coach WHERE created >= datetime('now','-2 hours') GROUP BY state
