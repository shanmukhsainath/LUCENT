(() => {
  const currentPath = window.location.pathname.toLowerCase();
  if (currentPath === '/ai/index.html' || currentPath === '/ai/'
      || currentPath === '/login/index.html' || currentPath === '/login/'
      || currentPath === '/register/index.html' || currentPath === '/register/') return;
  if (document.querySelector('.meetmind-assistant-launcher')) return;
  const link = document.createElement('a');
  link.className = 'meetmind-assistant-launcher';
  link.href = '/ai/index.html';
  link.setAttribute('aria-label', 'Open LUCENT AI chat');
  link.title = 'LUCENT AI chat';
  if (currentPath.includes('/meetings/detail')) link.dataset.meetingPage = 'true';
  link.innerHTML = '<span class="meetmind-assistant-mark" aria-hidden="true"><svg viewBox="0 0 32 32" fill="none"><path d="M6 16c0-4.5 3.5-8 8-8 3.3 0 5.1 2.5 7.9 8s4.5 8 8.1 8c2.2 0 4-1.8 4-4" transform="translate(-4 -2)" stroke="white" stroke-width="2.3" stroke-linecap="round"/><path d="M26 16c0 4.5-3.5 8-8 8-3.3 0-5.1-2.5-7.9-8S5.6 8 2 8" transform="translate(4 2)" stroke="white" stroke-width="2.3" stroke-linecap="round"/><circle cx="16" cy="16" r="14" stroke="white" stroke-opacity=".32"/></svg></span><span class="meetmind-assistant-copy">Ask LUCENT AI<small>Quick answers, anytime</small></span>';
  document.body.append(link);
  const style = document.createElement('link');
  style.rel = 'stylesheet';
  style.href = '/shared/assistant-launcher.css';
  document.head.append(style);
})();
