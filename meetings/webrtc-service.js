class MeetingWebRTCService {
  constructor({ localUserId = '', iceServers = [], onRemoteStream, onRemoteStreamRemoved, onConnectionState, onIceCandidate, onRenegotiate, onError }) {
    this.localUserId = localUserId;
    this.localStream = null;
    this.iceServers = iceServers.length ? iceServers : [{ urls: 'stun:stun.l.google.com:19302' }];
    this.callbacks = { onRemoteStream, onRemoteStreamRemoved, onConnectionState, onIceCandidate, onRenegotiate, onError };
    this.peers = new Map();
    this.pendingIceCandidates = new Map();
  }

  log(peer, event, details = {}) {
    console.info('[MeetMind WebRTC]', {
      participantId: peer.userId,
      event,
      ...details,
    });
  }

  setLocalStream(stream) {
    this.localStream = stream;
    return Promise.all([...this.peers.values()].map((peer) => this.syncTracks(peer)));
  }

  findSender(peer, kind) {
    return peer.connection.getTransceivers()
      .find((transceiver) => transceiver.sender.track?.kind === kind || transceiver.receiver.track?.kind === kind)
      ?.sender;
  }

  async syncTracks(peer) {
    const tracks = this.localStream?.getTracks() || [];
    for (const track of tracks) {
      const sender = this.findSender(peer, track.kind);
      if (sender) {
        if (sender.track?.id !== track.id) await sender.replaceTrack(track);
      } else {
        peer.connection.addTrack(track, this.localStream);
        peer.needsNegotiation = true;
      }
    }
    if (peer.needsNegotiation) await this.queueNegotiation(peer, true);
  }

  publishTrack(track, stream) {
    if (!track) return Promise.resolve();
    this.localStream = stream || this.localStream;
    return Promise.all([...this.peers.values()].map(async (peer) => {
      const sender = this.findSender(peer, track.kind);
      if (sender) await sender.replaceTrack(track);
      else {
        peer.connection.addTrack(track, this.localStream);
        peer.needsNegotiation = true;
        await this.queueNegotiation(peer, false);
      }
    }));
  }

  unpublishTrack(kind) {
    return Promise.all([...this.peers.values()].map((peer) => {
      const sender = this.findSender(peer, kind);
      return sender?.track ? sender.replaceTrack(null) : Promise.resolve();
    }));
  }

  setTrackEnabled(kind, enabled) {
    this.localStream?.getTracks().filter((track) => track.kind === kind).forEach((track) => { track.enabled = enabled; });
  }

  async createPeer(userId) {
    if (!userId) throw new Error('A participant ID is required.');
    if (this.peers.has(userId)) return this.peers.get(userId);
    const connection = new RTCPeerConnection({ iceServers: this.iceServers });
    const peer = {
      connection,
      userId,
      polite: this.localUserId < userId,
      makingOffer: false,
      ignoreOffer: false,
      needsNegotiation: false,
      negotiationQueue: Promise.resolve(),
      restartAttempts: 0,
      remoteStreams: new Map(),
      remoteStream: new MediaStream(),
      restartTimer: null,
      restartPromise: null,
      lastReportedState: null,
      loggedCandidatePairId: null,
    };
    this.peers.set(userId, peer);
    for (const track of this.localStream?.getTracks() || []) connection.addTrack(track, this.localStream);
    connection.addEventListener('track', (event) => {
      const { track } = event;
      if (!peer.remoteStream.getTracks().some((remoteTrack) => remoteTrack.id === track.id)) {
        peer.remoteStream.addTrack(track);
      }
      peer.remoteStreams.set(track.kind, peer.remoteStream);
      this.log(peer, 'remote track received', { kind: track.kind, trackId: track.id, streamCount: event.streams.length });
      this.callbacks.onRemoteStream?.(userId, peer.remoteStream, track.kind);
      track.addEventListener('ended', () => {
        peer.remoteStream.removeTrack(track);
        if (!peer.remoteStream.getTracks().some((remoteTrack) => remoteTrack.kind === track.kind)) {
          peer.remoteStreams.delete(track.kind);
        }
        if (peer.remoteStream.getTracks().length) {
          this.callbacks.onRemoteStream?.(userId, peer.remoteStream, track.kind);
        } else {
          this.callbacks.onRemoteStreamRemoved?.(userId);
        }
      }, { once: true });
    });
    connection.addEventListener('icecandidate', (event) => {
      if (event.candidate) {
        this.log(peer, 'ICE candidate generated', {
          type: event.candidate.type,
          protocol: event.candidate.protocol,
        });
        this.callbacks.onIceCandidate?.(userId, event.candidate);
      } else {
        this.log(peer, 'ICE candidate gathering complete');
      }
    });
    connection.addEventListener('negotiationneeded', () => this.queueNegotiation(peer, true));
    const reportState = () => {
      const state = connection.connectionState === 'connected' && ['connected', 'completed'].includes(connection.iceConnectionState)
        ? 'connected'
        : connection.connectionState === 'failed' ? 'failed'
          : connection.connectionState === 'disconnected' || connection.iceConnectionState === 'disconnected' ? 'unstable' : 'connecting';
      if (state !== peer.lastReportedState) {
        peer.lastReportedState = state;
        this.log(peer, 'connection state changed', {
          connectionState: connection.connectionState,
          iceConnectionState: connection.iceConnectionState,
          state,
        });
        this.callbacks.onConnectionState?.(userId, state);
      }
      if (state === 'connected') {
        peer.restartAttempts = 0;
        window.clearTimeout(peer.restartTimer);
        this.logSelectedCandidatePair(peer);
      }
      if (state === 'unstable') {
        window.clearTimeout(peer.restartTimer);
        peer.restartTimer = window.setTimeout(() => this.restartConnection(userId), 5000);
      }
      if (state === 'failed') this.restartConnection(userId);
    };
    connection.addEventListener('connectionstatechange', reportState);
    connection.addEventListener('iceconnectionstatechange', reportState);
    connection.addEventListener('icegatheringstatechange', () => {
      this.log(peer, 'ICE gathering state changed', { state: connection.iceGatheringState });
    });
    connection.addEventListener('signalingstatechange', () => {
      this.log(peer, 'signaling state changed', { state: connection.signalingState });
    });
    connection.addEventListener('icecandidateerror', (event) => {
      this.log(peer, 'ICE candidate error', { code: event.errorCode, url: event.url });
      this.callbacks.onError?.('Unable to establish a network path. Check TURN configuration and network access.', userId);
    });
    return peer;
  }

  async logSelectedCandidatePair(peer) {
    try {
      const stats = await peer.connection.getStats();
      const pair = [...stats.values()].find((report) =>
        report.type === 'candidate-pair' &&
        report.state === 'succeeded' &&
        (report.selected || report.nominated)
      );
      if (!pair || pair.id === peer.loggedCandidatePairId) return;
      peer.loggedCandidatePairId = pair.id;
      const local = stats.get(pair.localCandidateId);
      const remote = stats.get(pair.remoteCandidateId);
      this.log(peer, 'selected ICE candidate pair', {
        localCandidateType: local?.candidateType,
        remoteCandidateType: remote?.candidateType,
        localProtocol: local?.protocol,
        remoteProtocol: remote?.protocol,
        bytesReceived: pair.bytesReceived,
        bytesSent: pair.bytesSent,
      });
    } catch (error) {
      this.callbacks.onError?.(`Unable to inspect the media connection: ${error.message}`, peer.userId);
    }
  }

  queueNegotiation(peer, shouldOffer) {
    peer.negotiationQueue = peer.negotiationQueue.then(async () => {
      if (!shouldOffer || peer.connection.signalingState !== 'stable') return;
      peer.makingOffer = true;
      try {
        const offer = await peer.connection.createOffer();
        await peer.connection.setLocalDescription(offer);
        this.log(peer, 'SDP offer created');
        this.callbacks.onRenegotiate?.(peer.userId, peer.connection.localDescription);
      } finally {
        peer.makingOffer = false;
        peer.needsNegotiation = false;
      }
    }).catch((error) => this.callbacks.onError?.(`Negotiation failed: ${error.message}`, peer.userId));
    return peer.negotiationQueue;
  }

  async offer(userId) {
    const peer = await this.createPeer(userId);
    peer.needsNegotiation = true;
    await this.queueNegotiation(peer, true);
  }

  async handleSignal(message) {
    const payload = message.payload || {};
    const userId = payload.sender_user_id;
    if (!userId) return;
    const peer = await this.createPeer(userId);
    const connection = peer.connection;
    const offerCollision = message.type === 'OFFER' && (peer.makingOffer || connection.signalingState !== 'stable');
    if (message.type === 'OFFER') {
      peer.ignoreOffer = !peer.polite && offerCollision;
      if (peer.ignoreOffer) {
        this.log(peer, 'signaling message received', { type: message.type, ignored: true });
        return;
      }
    } else if (message.type === 'ICE_CANDIDATE' && peer.ignoreOffer) {
      return;
    } else if (message.type === 'ANSWER') {
      peer.ignoreOffer = false;
    }
    this.log(peer, 'signaling message received', { type: message.type, ignored: peer.ignoreOffer });
    if (message.type === 'OFFER') {
      if (offerCollision) await connection.setLocalDescription({ type: 'rollback' });
      await connection.setRemoteDescription(payload.description);
      this.log(peer, 'remote SDP offer applied');
      await this.applyPendingIceCandidates(userId, connection);
      const answer = await connection.createAnswer();
      await connection.setLocalDescription(answer);
      this.log(peer, 'SDP answer created');
      this.signaling?.sendAnswer?.(userId, connection.localDescription);
    } else if (message.type === 'ANSWER') {
      await connection.setRemoteDescription(payload.description);
      this.log(peer, 'remote SDP answer applied');
      await this.applyPendingIceCandidates(userId, connection);
    } else if (message.type === 'ICE_CANDIDATE') {
      if (!connection.remoteDescription) {
        const pending = this.pendingIceCandidates.get(userId) || [];
        pending.push(payload.candidate);
        this.pendingIceCandidates.set(userId, pending);
      } else {
        await connection.addIceCandidate(payload.candidate);
        this.log(peer, 'ICE candidate received');
      }
    }
  }

  async applyPendingIceCandidates(userId, connection) {
    const candidates = this.pendingIceCandidates.get(userId) || [];
    const peer = this.peers.get(userId);
    for (const candidate of candidates) {
      await connection.addIceCandidate(candidate);
      if (peer) this.log(peer, 'queued ICE candidate received');
    }
    this.pendingIceCandidates.delete(userId);
  }

  async restartConnection(userId) {
    const peer = this.peers.get(userId);
    if (!peer) return;
    if (peer.restartPromise) return peer.restartPromise;
    if (peer.restartAttempts >= 3) {
      this.callbacks.onError?.('Connection failed. Use Reconnect on the participant tile.', userId);
      this.callbacks.onConnectionState?.(userId, 'failed');
      return;
    }
    peer.restartPromise = (async () => {
      peer.restartAttempts += 1;
      if (peer.connection.connectionState !== 'closed') {
        try {
          const offer = await peer.connection.createOffer({ iceRestart: true });
          await peer.connection.setLocalDescription(offer);
          this.log(peer, 'ICE restart offer created and sent', { attempt: peer.restartAttempts });
          this.callbacks.onRenegotiate?.(userId, peer.connection.localDescription);
          return;
        } catch (error) {
          this.callbacks.onError?.(`ICE restart failed: ${error.message}`, userId);
        }
      }
      this.removePeer(userId);
      await this.createPeer(userId);
      await this.offer(userId);
    })().catch((error) => {
      this.callbacks.onError?.(`Reconnect failed: ${error.message}`, userId);
      this.callbacks.onConnectionState?.(userId, 'failed');
    }).finally(() => {
      peer.restartPromise = null;
    });
    return peer.restartPromise;
  }

  getParticipantMedia(userId) { return this.peers.get(userId)?.remoteStreams || null; }
  getStats(userId) { return this.peers.get(userId)?.connection.getStats() || Promise.resolve(null); }
  removePeer(userId) {
    const peer = this.peers.get(userId);
    if (!peer) return;
    window.clearTimeout(peer.restartTimer);
    peer.connection.close();
    this.peers.delete(userId);
    this.pendingIceCandidates.delete(userId);
    this.callbacks.onRemoteStreamRemoved?.(userId);
  }
  close() { [...this.peers.keys()].forEach((userId) => this.removePeer(userId)); }
}

window.MeetingWebRTCService = MeetingWebRTCService;
