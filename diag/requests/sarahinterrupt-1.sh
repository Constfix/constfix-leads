leadbot voice.loopback --report --summary --since-id 190
leadbot voice.loopback --report --summary --since-id 266
logs voice-agent --since 60m --tail 400 --grep interrupt
logs voice-agent --since 180m --tail 600 --grep barge-in|carried on|yields|barge-ins
