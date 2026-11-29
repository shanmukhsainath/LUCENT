# AI meeting captions and action items

MeetMind uses its authenticated meeting WebSocket and transcript table for live captions. When speech recognition is enabled, microphone audio arrives as 16 kHz mono PCM and is transcribed locally with faster-whisper. Interim text appears in live subtitles and the transcript panel; completed speech is stored with its speaker, timestamp, detected language, and confidence.

## Configuration

Set these values in the API server's `.env` (never in browser code):

```dotenv
SPEECH_ENABLED=true
WHISPER_MODEL=large-v3
WHISPER_DEVICE=auto
WHISPER_COMPUTE_TYPE=int8_float16
TASK_EXTRACTION_MODEL=openai/gpt-oss-20b
```

The local model is initialized once and shared by transcription requests. Hosts can enable automatic action-item extraction in Meeting settings. Existing transcript history remains accessible regardless of subtitle overlay preferences.

Meeting audio is processed locally for transcription while speech recognition is enabled. Transcript text can be sent for action-item extraction only after the host enables that feature. Configure the application's request and retention policies to meet your organization's requirements.

## Known deployment constraints

- Transcription latency depends on the available CPU/GPU and model compute type.
- The worker processes task detection sequentially per API process. Deploy one worker process unless queue coordination is moved to a shared queue.
- Transcription failures preserve the meeting audio/video and existing transcript history. Credentials and stack traces are not sent to meeting clients.
