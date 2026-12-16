# ENH1: landlord companies - firm detail (read-only)
sql: SELECT e.firm_id, e.type, substr(e.data,1,2500) d FROM events e WHERE e.firm_id IN (1633, 3050) AND e.type='verified' ORDER BY e.id DESC LIMIT 2
sql: SELECT f.id, f.source, substr(f.name,1,40) name, f.domain, b.sic, json_extract(e.data,'$.segment_by') sb, substr(json_extract(e.data,'$.pages'),1,160) pages FROM firms f JOIN events e ON e.id=(SELECT MAX(id) FROM events WHERE firm_id=f.id AND type='rejected') LEFT JOIN ch_bulk b ON b.company_no=f.company_no WHERE f.status='rejected' AND f.reject_reason LIKE 'no target segment fit%' AND f.checked_at >= datetime('now','-7 days') AND b.sic IN ('68201','68209','68100','68320','68310') ORDER BY b.sic, f.id DESC LIMIT 120
leadbot tools.reject_sample --reason segment --n 260 --hours 168
