# IMP6: RSH first run detail - what Companies House gave for societies, in-area ones, the 6 firms added (read-only)
sql: SELECT substr(company_no,1,2) pfx, (postcode IS NULL) no_pc, state, COUNT(*) n FROM rsh_providers WHERE state!='new' GROUP BY 1,2,3 ORDER BY n DESC LIMIT 20
sql: SELECT reg_no, name, corporate_form, company_no, postcode, area, state, substr(result,1,60) r FROM rsh_providers WHERE state!='new' AND (area IN ('E','EC','N','NW','SE','SW','W','WC','BR','CR','DA','EN','HA','IG','KT','RM','SM','TW','UB','WD','AL','CM','SS','ME','TN','GU','RH','SL','HP','LU','SG','RG') OR result LIKE 'added%') LIMIT 30
sql: SELECT f.id, f.name, f.website, f.status, substr(f.reject_reason,1,60) r, f.keyword FROM firms f WHERE f.source='rsh'
sql: SELECT corporate_form, COUNT(*) n FROM rsh_providers WHERE state!='new' AND postcode IS NULL AND company_no IS NOT NULL GROUP BY 1
