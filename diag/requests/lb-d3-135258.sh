logs voice-agent --since 3h --tail 60 --grep piper|pipecat-asterisk|faster-whisper|onnxruntime|selftest|installed
logs asterisk --since 3h --tail 40 --grep Asterisk 2|version|chan_websocket|res_websocket
logs voice-agent --since 1h --tail 40 --grep speech-to-text|STT|whisper
