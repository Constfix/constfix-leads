leadbot tools.reject_sample --reason segment --summary --n 400 --hours 336
sql: SELECT substr(reject_reason,1,70) r, name, domain, substr(coalesce(firm_type,''),1,40) ft, substr(coalesce(segment,''),1,12) seg FROM firms WHERE status='rejected' AND (reject_reason LIKE 'not a firm type%' OR reject_reason LIKE 'segment %switched off%') ORDER BY reject_reason, id DESC LIMIT 160
sql: SELECT name, domain, substr(coalesce(firm_type,''),1,40) ft, source FROM firms WHERE status='rejected' AND reject_reason LIKE 'no target segment fit%' ORDER BY id DESC LIMIT 60
