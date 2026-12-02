# Live speech

MeetMind sends 16 kHz mono microphone audio from the authenticated meeting WebSocket to Sarvam realtime speech recognition (`saaras:v4`). Interim recognition is broadcast as live subtitles and shown in the transcript panel. Completed utterances are translated with Sarvam Translate into the meeting-wide target language and stored with speaker, source text, translated text, source and target languages, and timestamps.

The shared language control lets participants choose the spoken source language and translated transcript language. Configure `SPEECH_ENABLED=true` and `SARVAM_API_KEY` on the API server. The key stays server-side.
