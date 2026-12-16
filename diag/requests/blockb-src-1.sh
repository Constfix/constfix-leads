sql: SELECT r.id, r.firm_id, f.name, f.source, f.keyword, r.category, r.from_addr, substr(r.subject,1,60) subj, substr(r.snippet,1,120) snip, r.received_at FROM replies r LEFT JOIN firms f ON f.id=r.firm_id WHERE r.category NOT IN ('autoack','newsletter','ooo','bounce') ORDER BY r.id DESC LIMIT 25
sql: SELECT category, COUNT(*) n FROM replies GROUP BY category ORDER BY n DESC
sql: SELECT r.id, f.name, r.category, r.from_addr, substr(r.subject,1,80) subj, substr(r.snippet,1,160) snip FROM replies r LEFT JOIN firms f ON f.id=r.firm_id WHERE lower(coalesce(f.name,'')||r.from_addr) LIKE '%courtney%' OR lower(coalesce(f.name,'')||r.from_addr) LIKE '%payinless%' OR lower(coalesce(f.name,'')||r.from_addr) LIKE '%defoe%'
leadbot finder.source_score --report --days 30
