# CONV1: what their forms said field by field (gravity / title / send-did-nothing), read-only
sql: SELECT json_extract(e.data,'$.message_id') mid, substr(e.data,1,1400) d FROM events e WHERE e.type='form_failed' AND json_extract(e.data,'$.message_id') IN (821,819,811,886,891,864,785,780)
leadbot forms.outline --message 819
leadbot forms.outline --message 811
leadbot forms.outline --message 864
leadbot forms.outline --message 780
