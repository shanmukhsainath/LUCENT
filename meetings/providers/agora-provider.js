class AgoraMediaProvider extends MediaProvider {
  connect({ meetingId, meetingType, selfUserId, apiUrl, accessToken, participants = [], callbacks = {} }) {
    this.meetingId = meetingId;
    this.meetingType = meetingType;
    this.selfUserId = selfUserId;
    this.apiUrl = apiUrl;
    this.accessToken = accessToken;
    this.callbacks = callbacks;
    this.participants = new Map();
    this.remoteStreams = new Map();
    this.pendingUsers = new Map();
    this.localTracks = new Map();
    this.localStream = null;
    this.joinPromise = null;
    this.client = null;
    this.mode = null;
    this.clientRole = null;
    this.selfRole = null;
    this.selfAudioEnabled = false;
    this.setParticipants(participants);
  }

  setParticipants(participants) {
    this.selfRole = participants.find((participant) => participant.user_id === this.selfUserId)?.role || this.selfRole;
    const activeParticipants = new Map();
    for (const participant of participants) {
      if (participant.user_id && participant.user_id !== this.selfUserId && !participant.left_at) {
        activeParticipants.set(String(participant.user_id), participant);
      }
    }
    this.participants = activeParticipants;
    for (const [uid, pending] of this.pendingUsers) {
      const userId = this.userIdForUid(uid);
      if (!userId) continue;
      this.pendingUsers.delete(uid);
      for (const mediaType of pending.mediaTypes) this.updateRemoteTrack(userId, pending.user, mediaType);
    }
    this.applyBroadcastRole().catch((error) => {
      this.callbacks.onError?.(`Unable to update live stream role: ${error.message}`);
    });
  }

  userIdForUid(uid) {
    const account = String(uid);
    if (account === `ai_${this.meetingId.replace(/-/g, '').toLowerCase()}`) return 'ai-bot';
    return [...this.participants.keys()].find((userId) => userId === account) || null;
  }

  async join() {
    if (this.joinPromise) return this.joinPromise;
    if (!window.AgoraRTC) throw new Error('Agora RTC SDK did not load. Check the network and reload the meeting.');
    this.joinPromise = this.joinRoom();
    try {
      await this.joinPromise;
    } catch (error) {
      this.joinPromise = null;
      throw error;
    }
  }

  async joinRoom() {
    const response = await fetch(
      `${this.apiUrl}/api/meetings/${encodeURIComponent(this.meetingId)}/agora-token`,
      { headers: { Authorization: `Bearer ${this.accessToken}` } },
    );
    const credentials = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(credentials.detail || 'Unable to authorize the Agora meeting.');

    this.mode = credentials.mode || (this.meetingType === 'broadcast' ? 'live' : 'rtc');
    this.client = window.AgoraRTC.createClient({ mode: this.mode, codec: 'vp8' });
    if (this.mode === 'live') {
      this.clientRole = credentials.client_role || (this.selfRole === 'viewer' ? 'audience' : 'host');
      await this.client.setClientRole(this.clientRole);
    }
    this.client.on('connection-state-change', (state) => {
      this.callbacks.onConnectionState?.(this.selfUserId, state === 'CONNECTED' ? 'connected' : 'connecting');
    });
    this.client.on('user-published', async (user, mediaType) => {
      try {
        await this.client.subscribe(user, mediaType);
        const userId = this.userIdForUid(user.uid);
        if (!userId) {
          const pending = this.pendingUsers.get(String(user.uid)) || { user, mediaTypes: new Set() };
          pending.mediaTypes.add(mediaType);
          this.pendingUsers.set(String(user.uid), pending);
          return;
        }
        this.updateRemoteTrack(userId, user, mediaType);
      } catch (error) {
        this.callbacks.onError?.(`Unable to subscribe to participant media: ${error.message}`, this.userIdForUid(user.uid));
      }
    });
    this.client.on('user-unpublished', (user, mediaType) => {
      const userId = this.userIdForUid(user.uid);
      if (!userId) return;
      this.removeRemoteTrack(userId, mediaType);
    });
    this.client.on('user-left', (user) => {
      const userId = this.userIdForUid(user.uid);
      if (!userId) return;
      this.remoteStreams.delete(userId);
      this.callbacks.onRemoteStreamRemoved?.(userId);
      this.callbacks.onConnectionState?.(userId, 'disconnected');
    });

    await this.client.join(credentials.app_id, credentials.channel, credentials.token, credentials.uid);
    this.volumeIndicatorHandler = (speakers = []) => {
      for (const speaker of speakers) {
        const uid = speaker.uid;
        const userId = uid === 0 || uid === '0' || uid == null
          ? this.selfUserId
          : this.userIdForUid(uid);
        if (!userId) continue;
        const audioEnabled = userId === this.selfUserId
          ? this.selfAudioEnabled
          : this.participants.get(String(userId))?.audio_enabled !== false;
        this.callbacks.onSpeakerActivity?.(userId, Number(speaker.level) || 0, audioEnabled);
      }
    };
    this.client.on('volume-indicator', this.volumeIndicatorHandler);
    this.client.enableAudioVolumeIndicator?.();
    await this.syncLocalTracks();
    this.callbacks.onConnectionState?.(this.selfUserId, 'connected');
  }

  updateRemoteTrack(userId, user, mediaType) {
    const track = mediaType === 'audio' ? user.audioTrack : user.videoTrack;
    if (!track) return;
    let stream = this.remoteStreams.get(userId);
    if (!stream) {
      stream = new MediaStream();
      this.remoteStreams.set(userId, stream);
    }
    const mediaTrack = track.getMediaStreamTrack();
    if (!stream.getTracks().some((existing) => existing.id === mediaTrack.id)) stream.addTrack(mediaTrack);
    this.callbacks.onRemoteStream?.(userId, stream, mediaType);
    this.callbacks.onConnectionState?.(userId, 'connected');
  }

  removeRemoteTrack(userId, mediaType) {
    const stream = this.remoteStreams.get(userId);
    if (!stream) return;
    stream.getTracks().filter((track) => track.kind === mediaType).forEach((track) => stream.removeTrack(track));
    if (stream.getTracks().length) this.callbacks.onRemoteStream?.(userId, stream, mediaType);
    else {
      this.remoteStreams.delete(userId);
      this.callbacks.onRemoteStreamRemoved?.(userId);
    }
  }

  async setLocalStream(stream) {
    this.localStream = stream;
    if (this.client && this.client.connectionState === 'CONNECTED') await this.syncLocalTracks();
  }

  publishTrack(_track, stream) {
    return this.setLocalStream(stream || this.localStream);
  }

  async syncLocalTracks() {
    if (!this.client || this.client.connectionState !== 'CONNECTED') return;
    if (this.mode === 'live' && this.clientRole === 'audience') {
      for (const kind of this.localTracks.keys()) await this.unpublishTrack(kind);
      return;
    }
    const activeTracks = new Map(
      (this.localStream?.getTracks() || [])
        .filter((track) => track.readyState === 'live')
        .map((track) => [track.kind, track]),
    );

    for (const [kind, publication] of this.localTracks) {
      if (activeTracks.get(kind)?.id === publication.sourceTrack.id) continue;
      await this.unpublishTrack(kind);
    }
    for (const [kind, sourceTrack] of activeTracks) {
      if (this.localTracks.has(kind)) continue;
      const agoraTrack = kind === 'audio'
        ? await window.AgoraRTC.createCustomAudioTrack({ mediaStreamTrack: sourceTrack })
        : await window.AgoraRTC.createCustomVideoTrack({ mediaStreamTrack: sourceTrack });
      try {
        await this.client.publish(agoraTrack);
        this.localTracks.set(kind, { sourceTrack, agoraTrack });
      } catch (error) {
        agoraTrack.close();
        throw error;
      }
    }
  }

  async unpublishTrack(kind) {
    const publication = this.localTracks.get(kind);
    if (!publication) return;
    this.localTracks.delete(kind);
    try {
      await this.client?.unpublish(publication.agoraTrack);
    } finally {
      publication.agoraTrack.close();
    }
  }

  async applyBroadcastRole() {
    if (
      this.mode !== 'live'
      || !this.client
      || this.client.connectionState !== 'CONNECTED'
    ) return;
    const nextRole = this.selfRole === 'viewer' ? 'audience' : 'host';
    if (nextRole === this.clientRole) return;
    if (nextRole === 'audience') {
      for (const kind of this.localTracks.keys()) await this.unpublishTrack(kind);
      this.clientRole = 'audience';
    }
    const response = await fetch(
      `${this.apiUrl}/api/meetings/${encodeURIComponent(this.meetingId)}/agora-token`,
      { headers: { Authorization: `Bearer ${this.accessToken}` } },
    );
    const credentials = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(credentials.detail || 'Unable to renew the Agora stream role.');
    await this.client.renewToken(credentials.token);
    await this.client.setClientRole(nextRole);
    this.clientRole = nextRole;
    if (nextRole === 'host') await this.syncLocalTracks();
  }

  setAudioEnabled(enabled) {
    this.selfAudioEnabled = Boolean(enabled);
    const track = this.localStream?.getAudioTracks()[0];
    if (track) track.enabled = enabled;
  }

  setVideoEnabled(enabled) {
    const track = this.localStream?.getVideoTracks()[0];
    if (track) track.enabled = enabled;
  }

  getParticipantMedia(userId) {
    return this.remoteStreams.get(userId) || null;
  }

  removePeer(userId) {
    this.participants.delete(String(userId));
    this.remoteStreams.delete(userId);
    this.callbacks.onRemoteStreamRemoved?.(userId);
  }

  participantIds() {
    return [...this.remoteStreams.keys()];
  }

  async disconnect() {
    if (this.volumeIndicatorHandler) this.client?.off?.('volume-indicator', this.volumeIndicatorHandler);
    this.client?.disableAudioVolumeIndicator?.();
    this.volumeIndicatorHandler = null;
    for (const kind of this.localTracks.keys()) await this.unpublishTrack(kind);
    if (this.client?.connectionState === 'CONNECTED') await this.client.leave();
    this.client = null;
    this.joinPromise = null;
    this.mode = null;
    this.clientRole = null;
    this.remoteStreams.clear();
    this.pendingUsers.clear();
  }
}

window.AgoraMediaProvider = AgoraMediaProvider;
