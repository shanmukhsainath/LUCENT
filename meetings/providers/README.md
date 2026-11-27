# Media providers

The workspace currently uses `AgoraMediaProvider` in `agora-provider.js`. It
implements the contract in `../media-provider.js` with Agora RTC channel
membership and server-issued tokens. The provider does not contain application
credentials; Agora App ID and App Certificate are configured on the backend.

The old mesh provider is no longer loaded by the meeting page.
