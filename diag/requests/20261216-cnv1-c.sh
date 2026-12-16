# CONV1 c: first try vs retry; today's failures; proof pictures of 'not sure' and 'form unchanged'
sql: SELECT CASE WHEN EXISTS(SELECT 1 FROM messages p WHERE p.firm_id=m.firm_id AND p.channel='form' AND p.id<m.id AND p.status IN ('failed','sent','blocked')) THEN 'retry' ELSE 'first' END k, substr(m.created_at,1,10) d, m.status, COALESCE(m.proof_level,'-') lvl, COUNT(*) n FROM messages m WHERE m.channel='form' AND m.created_at>=datetime('now','-48 hours') AND m.status IN ('sent','failed') GROUP BY 1,2,3,4 ORDER BY 2,1,3,4
sql: SELECT substr((SELECT COALESCE(p.blocked_reason,p.status) FROM messages p WHERE p.firm_id=m.firm_id AND p.channel='form' AND p.id<m.id AND p.status IN ('failed','blocked') ORDER BY p.id DESC LIMIT 1),1,60) prev, m.status, COALESCE(m.proof_level,'-') lvl, COUNT(*) n FROM messages m WHERE m.channel='form' AND m.created_at>=date('now') AND m.status IN ('sent','failed') AND EXISTS(SELECT 1 FROM messages p WHERE p.firm_id=m.firm_id AND p.channel='form' AND p.id<m.id AND p.status IN ('failed','blocked')) GROUP BY 1,2,3 ORDER BY n DESC LIMIT 60
leadbot tools.failure_report --hours 12 --top 30
sql: SELECT m.id, f.domain, m.created_at, substr(m.blocked_reason,1,120) reason FROM messages m JOIN firms f ON f.id=m.firm_id WHERE m.channel='form' AND m.status='failed' AND m.created_at>=datetime('now','-3 hours') ORDER BY m.id DESC
shot 785
shot 780
shot 730
shot 715
shot 668
shot 637
shot 729
shot 677
shot 663
shot 615
shot 571
shot 542
shot 433
shot 396
shot 343
shot 293
