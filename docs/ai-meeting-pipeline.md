# AI meeting captions and action items

MeetMind uses its authenticated meeting WebSocket and transcript table for live original-language captions. When speech recognition is enabled, microphone audio arrives as 16 kHz mono PCM and is sent to Groq Whisper Large V3 through the audio transcriptions endpoint. Interim text appears as live captions; completed speech is stored with its speaker, timestamp, detected language, and confidence.

## Configuration

Set these values in the API server's `.env` (never in browser code):

```dotenv
SPEECH_ENABLED=true
GROQ_WHISPER_MODEL=whisper-large-v3
GROQ_API_KEY=
TASK_EXTRACTION_MODEL=openai/gpt-oss-20b
```

The Groq async client is shared by transcription requests. Hosts can enable automatic action-item extraction in Meeting settings. Existing transcript history remains accessible regardless of caption overlay preferences.

Meeting audio is sent to Groq only for transcription while speech recognition is enabled. Transcript text can be sent for action-item extraction only after the host enables that feature. Keep credentials server-side. Configure the application's request and retention policies to meet your organization's requirements.

## Known deployment constraints

- Groq service latency and rate limits depend on account and region.
- The worker processes task detection sequentially per API process. Deploy one worker process unless queue coordination is moved to a shared queue.
- Transcription failures preserve the meeting audio/video and existing transcript history. Credentials and stack traces are not sent to meeting clients.
