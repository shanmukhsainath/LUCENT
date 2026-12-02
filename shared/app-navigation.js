(() => {
  const path = window.location.pathname.toLowerCase();
  if (path.startsWith('/dashboard/') || path.includes('/meetings/detail') || path === '/' || path.endsWith('/login/index.html') || path.endsWith('/register/index.html')) return;

  let token = null;
  try { token = sessionStorage.getItem('meetmind_access_token'); } catch { return; }
  if (!token) return;

  const links = [
    ['/dashboard/index.html', 'Dashboard', ['/dashboard/']],
    ['/dashboard/meetings.html', 'Meetings', ['/meetings/create/', '/meetings/join/', '/dashboard/meetings.html']],
    ['/chat/index.html', 'Messages', ['/chat/']],
    ['/dashboard/meetings.html?open=whiteboard', 'Whiteboard', ['/whiteboard/']],
    ['/ai/index.html', 'AI Assistant', ['/ai/']],
    ['/dashboard/tasks.html', 'Tasks', ['/dashboard/tasks.html']],
  ];
  const nav = document.createElement('header');
  nav.className = 'lucent-app-nav';
  nav.innerHTML = `<a class="lucent-nav-brand" href="/dashboard/index.html" aria-label="LUCENT dashboard"><span aria-hidden="true">✦</span>LUCENT</a><nav aria-label="Primary navigation">${links.map(([href, label, matches]) => {
    const isWhiteboardView = path.endsWith('/dashboard/meetings.html') && new URLSearchParams(location.search).get('open') === 'whiteboard';
    const active = label === 'Whiteboard' ? isWhiteboardView : matches.some((match) => path.includes(match)) && !(label === 'Meetings' && isWhiteboardView);
    const title = label === 'Whiteboard' ? 'Open a meeting first, then choose Whiteboard in its workspace.' : '';
    return `<a href="${href}"${active ? ' aria-current="page"' : ''}${title ? ` title="${title}"` : ''}>${label}</a>`;
  }).join('')}</nav><div class="lucent-nav-account"><button type="button" class="lucent-account-trigger" aria-expanded="false" aria-haspopup="menu"><span class="lucent-account-initials">…</span><span class="lucent-account-name">Account</span><span aria-hidden="true">⌄</span></button><div class="lucent-account-menu" role="menu" hidden><a href="/dashboard/index.html?openSettings=1" role="menuitem">Profile and settings</a><button type="button" data-lucent-sign-out role="menuitem">Sign out</button></div></div>`;
  document.body.classList.add('has-lucent-nav');
  document.body.prepend(nav);

  const trigger = nav.querySelector('.lucent-account-trigger');
  const menu = nav.querySelector('.lucent-account-menu');
  trigger.addEventListener('click', () => {
    const open = trigger.getAttribute('aria-expanded') !== 'true';
    trigger.setAttribute('aria-expanded', String(open));
    menu.hidden = !open;
  });
  nav.querySelector('[data-lucent-sign-out]').addEventListener('click', () => {
    try {
      sessionStorage.removeItem('meetmind_access_token');
      sessionStorage.removeItem('meetmind_user');
    } catch { /* Continue to sign-in even when browser storage is restricted. */ }
    window.location.replace('/login/index.html');
  });
  document.addEventListener('click', (event) => {
    if (!nav.querySelector('.lucent-nav-account').contains(event.target)) {
      trigger.setAttribute('aria-expanded', 'false');
      menu.hidden = true;
    }
  });

  const apiUrl = window.MEETMIND_API_URL || ((['localhost', '127.0.0.1'].includes(location.hostname)) ? `${location.protocol}//${location.hostname}:8000` : 'https://lucent-hqi0.onrender.com');
  fetch(`${apiUrl}/api/auth/me`, { headers: { Authorization: `Bearer ${token}` } })
    .then((response) => response.ok ? response.json() : null)
    .then((user) => {
      if (!user) return;
      const name = user.name || user.email || 'Account';
      nav.querySelector('.lucent-account-name').textContent = name;
      nav.querySelector('.lucent-account-initials').textContent = name.split(/\s+/).filter(Boolean).slice(0, 2).map((part) => part[0]).join('').toUpperCase() || 'LU';
    })
    .catch(() => { nav.querySelector('.lucent-account-name').textContent = 'Account'; });
})();
