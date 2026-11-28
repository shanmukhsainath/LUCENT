# Meeting speech transcription

MeetMind receives microphone audio through the authenticated meeting WebSocket as 16 kHz mono PCM. The server packages completed phrases as WAV and sends them to Groq Whisper Large V3 through the audio transcriptions endpoint. Interim segments power live original-language captions; completed segments are stored with their speaker, timestamps, detected language, and confidence.

Configure these values on the API server only:

```dotenv
SPEECH_ENABLED=true
GROQ_API_KEY=your_server_side_groq_key
GROQ_WHISPER_MODEL=whisper-large-v3
```

The Transcript panel displays original-language text and includes a per-user spoken-language hint. Auto detect omits the optional language parameter; selecting a language passes its ISO-639-1 code to the transcription request. Agora continues sending audio to the existing transcription pipeline while speech recognition is enabled.
