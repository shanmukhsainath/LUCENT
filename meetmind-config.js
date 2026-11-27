(() => {
  const isLocal = ['localhost', '127.0.0.1'].includes(window.location.hostname);
  if (!isLocal && !window.MEETMIND_API_URL) {
    window.MEETMIND_API_URL = 'https://lucent-hqi0.onrender.com';
  }
  if (window.MEETMIND_API_URL) {
    window.MEETMIND_API_URL = window.MEETMIND_API_URL.replace(/\/+$/, '');
  }
  // Set this only if signaling is hosted at a different origin from the API.
  // window.MEETMIND_WS_URL = 'wss://api.example.com';
})();
