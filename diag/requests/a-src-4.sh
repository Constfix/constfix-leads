sql: SELECT postcode, COUNT(*) n, MAX(company_no) newest_no FROM rmc_self WHERE office='shared' GROUP BY postcode ORDER BY n DESC LIMIT 12
sql: SELECT p.postcode, p.n, (SELECT company_no FROM rmc_self r WHERE r.postcode=p.postcode AND r.office='shared' ORDER BY COALESCE(incorporated,'') DESC LIMIT 1) no FROM (SELECT postcode, COUNT(*) n FROM rmc_self WHERE office='shared' GROUP BY postcode) p WHERE p.n BETWEEN 3 AND 9 ORDER BY substr(p.postcode,2) LIMIT 15
sql: SELECT COUNT(*) n, SUM(status IN ('verified','contacted','replied')) good, SUM(status IN ('verified','contacted','replied') AND channel='form') form FROM firms WHERE segment='core'
sql: SELECT COUNT(*) FROM firms WHERE status IN ('verified','contacted','replied') AND channel='form' AND COALESCE(form_notes,'') NOT LIKE '%"captcha": true%'
sql: SELECT substr(reject_reason,1,60) r, COUNT(*) n FROM firms WHERE status='rejected' AND created_at >= datetime('now','-3 days') GROUP BY r ORDER BY n DESC LIMIT 15
