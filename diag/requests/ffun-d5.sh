leadbot finder.claude_sites --measure --days 7
leadbot finder.claude_search --report
leadbot finder.relook --report
leadbot finder.legal_relook --report
leadbot finder.brave --report
leadbot finder.agent_fold --report --top 10
sql: SELECT substr(ts,1,10) d, COUNT(*) runs, SUM(json_extract(data,'$.new')) new FROM events WHERE type='discovery_run' AND ts >= '2026-12-15' GROUP BY 1
sql: SELECT substr(ts,1,10) d, json_extract(data,'$.why') why, COUNT(*) n FROM events WHERE type IN ('ch_resting','discovery_rest') AND ts >= '2026-12-15' GROUP BY 1,2
