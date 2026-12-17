leadbot voice.loopback --report --max-calls 0
stats
leadbot voice.loopback --report --persona quick --max-calls 3 --wait 60
stats
logs voice-agent --since 15m --tail 120 --grep robot|Robot|loopback|Piper|piper|call ended|Traceback|Error|error
logs asterisk --since 15m --tail 60 --grep robot|Local|WebSocket|ERROR|WARNING
asterisklog
