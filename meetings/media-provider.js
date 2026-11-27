/**
 * Media-provider contract used by the meeting workspace.
 *
 * A provider owns media transport and signaling. The workspace only supplies
 * authenticated signaling callbacks and reacts to provider callbacks.
 */
class MediaProvider {
  connect(_options) { throw new Error('Media provider connect() is not implemented.'); }
  join() { throw new Error('Media provider join() is not implemented.'); }
  disconnect() {}
  setParticipants(_participants) {}
  setLocalStream(_stream) {}
  publishTrack(_track, _stream, _kind) {}
  unpublishTrack(_kind) {}
  setAudioEnabled(_enabled) {}
  setVideoEnabled(_enabled) {}
  getParticipantMedia(_userId) { return null; }
  handleSignal(_message) {}
  restartConnection(_userId) {}
  getStats(_userId) { return Promise.resolve(null); }
}

function createMediaProvider() {
  if (!window.AgoraMediaProvider) throw new Error('The Agora media provider failed to load.');
  return new window.AgoraMediaProvider();
}

window.MediaProvider = MediaProvider;
window.createMediaProvider = createMediaProvider;
