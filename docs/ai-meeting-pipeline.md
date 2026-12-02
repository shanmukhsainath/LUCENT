# AI meeting pipeline

Meeting audio captions use the authenticated meeting WebSocket and Sarvam realtime STT (`saaras:v4`). Interim text is delivered live to captions and the transcript panel. Completed utterances are translated to the meeting-wide target language using Sarvam Translate and stored with their source text and speaker metadata. AI chat and task detection remain separate meeting features.
