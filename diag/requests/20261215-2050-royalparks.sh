# auto-ack from The Royal Parks visitor support 20:22 UTC - which source found them, and today's auto-acked firms
version
status
sql: SELECT f.id, f.name, f.domain, f.source, f.segment, f.firm_type, f.channel, m.created_at, m.status, m.proof_level FROM firms f LEFT JOIN messages m ON m.firm_id=f.id WHERE f.domain LIKE '%royalparks%' OR f.name LIKE '%Royal Parks%' OR f.domain LIKE '%panekpuglesi%' OR f.domain LIKE '%eccord%' LIMIT 10
leadbot supply --report
