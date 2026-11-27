# Real-time meeting media

MeetMind uses the Agora Web SDK for live audio and video. The authenticated
application WebSocket continues to handle the participant roster, chat, meeting
events, and live transcription; media is published to Agora RTC channels.

## Meeting and channel lifecycle

MeetMind creates and stores the meeting record, schedule, and participant
permissions in its application database. When an authorized participant enters
the room, the backend issues an RTC token and the browser joins the
meeting-specific Agora channel with the Web SDK. Agora makes the RTC channel
active as clients join; it is not a persistent meeting object created through a
REST call. The RTC Channel Management REST API is for operations such as
querying active channels and managing user privileges, not creating RTC rooms.
Audio and video still require the RTC SDK.

## Agora configuration

Set these variables on the **backend only**:

- `AGORA_APP_ID`: the Agora project App ID.
- `AGORA_APP_CERTIFICATE`: the App Certificate for that project.

The App Certificate is not the RESTful API Customer Secret. Do not put either
secret in browser configuration, source control, or this repository's frontend.
The authenticated `GET /api/meetings/{meeting_id}/agora-token` endpoint checks
meeting membership and issues a one-hour publisher token for the meeting's
Agora channel. Configure the variables in `.env` for local development and in
the API host's secret environment for deployment.

The meeting page loads the pinned Agora Web SDK 4.24.10 from jsDelivr. The
backend installs the `agora-token-builder` dependency from `requirements.txt`.
Serve the frontend over HTTPS (or localhost during development) to allow
camera and microphone permissions.

## Live translation and summaries

Live translated captions are available in the meeting's Transcript panel for
hosts and participants. Select a speaking language, caption language, and
microphone or shared-tab audio, then start captions. The backend must have
`SPEECH_ENABLED=true`; its speech and translation models initialize at API
startup.

The host can choose **More → Generate AI summary**. Summaries are generated
from saved transcript segments, so speech transcription must be enabled and
there must be at least one transcript. Configure `LLM_PROVIDER`,
`LLM_API_KEY`, and the desired `LLM_MODEL` on the backend. The LLM provider
receives the transcript text to generate the summary.

## Validation

Test with two accounts on separate devices and networks. Confirm both can
create/join a meeting, publish and receive camera/microphone tracks, mute and
unmute, and leave/rejoin. In the Transcript panel, test live captions in both
directions and verify language selection. After speech has been transcribed,
generate a summary and check its key points and action items against the
conversation. The Agora App Certificate and model/API keys must never appear
in browser requests or frontend files.
