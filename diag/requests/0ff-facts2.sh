sql: SELECT j.key, substr(CAST(j.value AS TEXT),1,280) FROM kv, json_each(kv.value) j WHERE kv.key='company_profile'
sql: SELECT key, substr(value,1,200) FROM kv WHERE key LIKE 'company_profile%' OR key LIKE 'profile%'
