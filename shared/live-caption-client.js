class LiveCaptionClient {
  constructor({ apiUrl, source, target, onCaption, onStatus, onInactive }) {
    this.apiUrl = apiUrl;
    this.source = source;
    this.target = target;
    this.onCaption = onCaption;
    this.onStatus = onStatus;
    this.onInactive = onInactive;
    this.active = false;
    this.socket = null;
    this.context = null;
    this.sourceNode = null;
    this.worklet = null;
    this.silentGain = null;
    this.reconnectTimer = null;
    this.reconnectDelay = 1000;
  }

  async start(stream) {
    if (!window.AudioWorkletNode || !window.AudioContext) {
      throw new Error('This browser does not support live audio capture.');
    }
    if (!stream?.getAudioTracks().some((track) => track.readyState === 'live')) {
      throw new Error('The selected audio source did not provide an active audio track.');
    }

    this.active = true;
    try {
      this.context = new AudioContext({ sampleRate: 16000 });
      await this.context.audioWorklet.addModule(
        new URL('/meetings/live-audio-worklet.js', window.location.origin),
      );
      if (!this.active) return;
      this.sourceNode = this.context.createMediaStreamSource(stream);
      this.worklet = new AudioWorkletNode(this.context, 'live-pcm-processor');
      this.silentGain = this.context.createGain();
      this.silentGain.gain.value = 0;
      this.worklet.port.onmessage = ({ data }) => this.sendAudio(data);
      this.sourceNode.connect(this.worklet);
      this.worklet.connect(this.silentGain);
      this.silentGain.connect(this.context.destination);
      await this.context.resume();
      this.onStatus?.('Connecting…');
      this.connectSocket();
    } catch (error) {
      this.stop('Stopped');
      throw error;
    }
  }

  sendAudio(data) {
    if (
      !this.active
      || this.socket?.readyState !== WebSocket.OPEN
      || data?.type !== 'audio'
      || !data.samples?.length
    ) return;
    const pcm = new Int16Array(data.samples.length);
    for (let index = 0; index < data.samples.length; index += 1) {
      const sample = Math.max(-1, Math.min(1, data.samples[index]));
      pcm[index] = sample < 0 ? sample * 32768 : sample * 32767;
    }
    this.socket.send(pcm.buffer);
  }

  connectSocket() {
    if (!this.active) return;
    const socketUrl = new URL('/ws/live', this.apiUrl);
    socketUrl.protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    socketUrl.searchParams.set('src', this.source);
    socketUrl.searchParams.set('tgt', this.target);
    const socket = new WebSocket(socketUrl);
    this.socket = socket;
    socket.binaryType = 'arraybuffer';
    socket.addEventListener('open', () => {
      if (!this.active || this.socket !== socket) {
        socket.close();
        return;
      }
      this.reconnectDelay = 1000;
      this.onStatus?.('Listening');
    });
    socket.addEventListener('message', (event) => {
      if (!this.active || this.socket !== socket) return;
      let message;
      try {
        message = JSON.parse(event.data);
      } catch {
        return;
      }
      if (message.type === 'status') this.onStatus?.('Listening');
      else if (message.type === 'error') this.onStatus?.(message.message || 'Live translation failed.', true);
      else if (message.type === 'caption') this.onCaption?.(message);
    });
    socket.addEventListener('error', () => {
      if (this.active && this.socket === socket) this.onStatus?.('Connection error; reconnecting…', true);
    });
    socket.addEventListener('close', (event) => {
      if (!this.active || this.socket !== socket) return;
      this.socket = null;
      if (event.code === 1008 || event.code === 1011) {
        this.active = false;
        this.closeAudio();
        this.onStatus?.(event.reason || 'Live translation is unavailable.', true);
        this.onInactive?.();
        return;
      }
      this.onStatus?.('Reconnecting…');
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = setTimeout(() => this.connectSocket(), this.reconnectDelay);
      this.reconnectDelay = Math.min(this.reconnectDelay * 2, 10000);
    });
  }

  closeAudio() {
    this.worklet?.port.close();
    this.worklet?.disconnect();
    this.sourceNode?.disconnect();
    this.silentGain?.disconnect();
    this.worklet = null;
    this.sourceNode = null;
    this.silentGain = null;
    if (this.context && this.context.state !== 'closed') {
      this.context.close().catch((error) => console.warn('Unable to close audio context:', error));
    }
    this.context = null;
  }

  stop(message = 'Stopped') {
    this.active = false;
    clearTimeout(this.reconnectTimer);
    this.reconnectTimer = null;
    const socket = this.socket;
    this.socket = null;
    socket?.close(1000, 'Capture stopped');
    this.closeAudio();
    this.onStatus?.(message);
    this.onInactive?.();
  }
}

window.LiveCaptionClient = LiveCaptionClient;
