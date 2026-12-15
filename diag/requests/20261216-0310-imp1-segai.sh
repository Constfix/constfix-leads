# IMP1: did the AI segment check ever succeed? verified-by-AI vs rejected, 15 Dec, by hour
sql: SELECT strftime('%H', e.ts) AS hour_utc, SUM(e.type='verified' AND COALESCE(json_extract(e.data,'$.segment_score'),0)=0) AS verified_by_ai, SUM(e.type='verified') AS verified, SUM(e.type='rejected' AND json_extract(e.data,'$.reason') LIKE 'no target segment%') AS no_segment FROM events e WHERE e.ts >= datetime('now','-30 hours') AND e.type IN ('verified','rejected') GROUP BY hour_utc ORDER BY hour_utc
sql: SELECT strftime('%H', ts) AS hour_utc, COUNT(*) AS segment_calls FROM spend WHERE note='checker:segment' AND ts >= datetime('now','-30 hours') GROUP BY hour_utc ORDER BY hour_utc
version
