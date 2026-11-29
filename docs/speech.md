# Meeting speech transcription

MeetMind receives microphone audio through the authenticated meeting WebSocket as 16 kHz mono PCM. The API server transcribes it locally with faster-whisper. The configured model is downloaded on first use and cached for subsequent meeting transcription. Interim recognition powers live subtitles and the live transcript panel; completed utterances are stored with their speaker, timestamps, detected language, and confidence.

Configure these values on the API server only:

```dotenv
SPEECH_ENABLED=true
WHISPER_MODEL=large-v3
WHISPER_DEVICE=auto
WHISPER_COMPUTE_TYPE=int8_float16
```

The Transcript panel displays detected-language text. Whisper detects spoken languages automatically; no language hint is required. Agora continues sending audio to the transcription pipeline while speech recognition is enabled.
