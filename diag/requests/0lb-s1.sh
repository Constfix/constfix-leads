leadbot voice.loopback --report --max-calls 0
logs voice-agent --since 20m --tail 80 --grep robot|Robot|loopback|Piper|piper|Traceback|Error|call ended: hearing
stats
