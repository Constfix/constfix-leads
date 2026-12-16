# REVIEW1 round 6 (release-5 blockb 2769c97): which stored stop / complaint replies the new form_copy() rule would clear
sql: SELECT id, firm_id, category, substr(subject,1,60) subj, substr(replace_none,1,1) x FROM (SELECT r.*, '' AS replace_none FROM replies r) WHERE 1=0
sql: SELECT category, COUNT(*) n, SUM(lower(trim(COALESCE(subject,''))) LIKE 're:%') re_prefix FROM replies WHERE category IN ('stop','complaint') GROUP BY 1
