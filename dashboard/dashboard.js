const API_URL = window.MEETMIND_API_URL || ((window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1') ? `${window.location.protocol}//${window.location.hostname}:8000` : 'https://lucent-hqi0.onrender.com');
const TOKEN_KEY = 'meetmind_access_token';
const token = sessionStorage.getItem(TOKEN_KEY);
if (!token) window.location.replace('../login/index.html');
const authHeaders = { Authorization: `Bearer ${token}` };
let currentUser = null;
let settingsReturnFocus = null;

function initials(name = '') { return name.split(' ').filter(Boolean).slice(0, 2).map((part) => part[0]).join('').toUpperCase() || 'MM'; }
function setProfileAvatar(element, user) {
  element.replaceChildren(document.createTextNode(initials(user?.name || '')));
  try {
    const imageUrl = new URL(user?.profile_picture_url || '');
    if (!['https:', 'http:'].includes(imageUrl.protocol)) return;
    const image = document.createElement('img');
    image.src = imageUrl.href;
    image.alt = '';
    image.loading = 'lazy';
    image.className = 'profile-avatar-image';
    image.onerror = () => setProfileAvatar(element, { ...user, profile_picture_url: null });
    element.replaceChildren(image);
  } catch { /* Keep the account initials when no valid image URL is saved. */ }
}
function escapeHtml(value = '') { return String(value).replace(/[&<>'"]/g, (character) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;' }[character])); }
function meetingCard(meeting) { return `<article class="meeting-card"><div class="meeting-card-top"><span class="meeting-symbol">◌</span><span class="status-pill">${escapeHtml(meeting.status)}</span></div><h3>${escapeHtml(meeting.title)}</h3><p>${escapeHtml(meeting.meeting_type)} · ${escapeHtml(formatDashboardDate(meeting.start_time || meeting.created_at))}</p><a class="card-link" href="../meetings/detail.html?id=${encodeURIComponent(meeting.id)}">Open workspace <span>→</span></a></article>`; }
function formatDashboardDate(value) { return value ? new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' }).format(new Date(value)) : 'Date not set'; }
function upcomingCard(meeting) { return `<article class="upcoming-card"><span class="upcoming-date">${escapeHtml(formatDashboardDate(meeting.start_time))}</span><div><b>${escapeHtml(meeting.title)}</b><small>${escapeHtml(meeting.meeting_type)} · ${escapeHtml(meeting.privacy_mode || 'private')}</small></div><a class="card-link" href="../meetings/detail.html?id=${encodeURIComponent(meeting.id)}">Open <span>→</span></a></article>`; }
function taskCard(task) { return `<article class="task-card"><span class="task-check">${task.status === 'completed' ? '✓' : '○'}</span><div><h3>${escapeHtml(task.title)}</h3><p>${escapeHtml(task.meeting_title || 'Meeting task')}${task.due_at ? ` · Due ${escapeHtml(formatDashboardDate(task.due_at))}` : ''}</p></div><a class="task-arrow" aria-label="Open related meeting" href="../meetings/detail.html?id=${encodeURIComponent(task.meeting_id)}">→</a></article>`; }
function renderShell(user = {}) {
  const name = user.name || 'Workspace';
  const userInitials = initials(name);
  document.querySelector('#sidebar').innerHTML = `<div class="brand"><span class="brand-mark">✦</span><span>LUCENT</span></div><nav class="nav" aria-label="Primary navigation"><a class="nav-item active" href="index.html"><span>◉</span>Dashboard</a><a class="nav-item" href="../chat/index.html"><span>✉</span>Messages</a><a class="nav-item" href="meetings.html"><span>◌</span>Meetings</a><a class="nav-item" href="meetings.html?open=whiteboard" title="Open a meeting workspace, then choose Whiteboard."><span>▧</span>Whiteboard</a><a class="nav-item" href="tasks.html"><span>✓</span>Tasks</a><a class="nav-item" href="notes.html"><span>▤</span>Notes</a><a class="nav-item" href="../ai/index.html"><span>✦</span>AI chat</a></nav><div class="sidebar-bottom"><button class="nav-item" data-action="settings-open"><span>⚙</span>Profile and settings</button><button class="logout-button" data-action="logout">Log out</button></div>`;
  document.querySelector('#header').innerHTML = `<button class="mobile-menu-button" data-action="toggle-menu" aria-label="Toggle navigation" aria-expanded="false">☰</button><div class="breadcrumb"><span>Workspace</span><span>/</span><b>Dashboard</b></div><div class="header-actions"><button class="icon-button theme-toggle" data-action="theme-toggle" aria-label="Switch to dark theme" title="Switch theme">☾</button><button class="button button-outline header-join" data-action="join-meeting">Join meeting</button><button class="button button-primary header-create" data-action="create-meeting"><span>＋</span> Create meeting</button><div class="profile-menu"><button class="profile-button" data-action="profile" aria-expanded="false" aria-haspopup="menu"><span class="avatar avatar-teal">${userInitials}</span><span class="profile-name">${escapeHtml(name)}</span><span class="chevron">⌄</span></button><div class="profile-dropdown hidden" role="menu"><div class="profile-summary"><span class="avatar avatar-teal">${userInitials}</span><span><b>${escapeHtml(name)}</b><small>${user.name ? 'Signed in' : 'Loading profile…'}</small></span></div><a href="#overview" role="menuitem">Dashboard</a><a href="#meetings" role="menuitem">Meetings</a><a href="#tasks" role="menuitem">Tasks</a><a href="#notes" role="menuitem">Notes</a><button data-action="settings-open" role="menuitem">Profile and settings</button><button data-action="logout" role="menuitem">Sign out</button></div></div></div>`;
  applyDashboardTheme();
  document.querySelectorAll('.avatar-teal').forEach((avatar) => setProfileAvatar(avatar, user));
}
function render(meetings, user, tasks = []) {
  currentUser = user;
  renderShell(user);
  document.querySelector('#welcomeName').textContent = user.name.split(' ')[0];
  const now = Date.now();
  const recentCutoff = now - 30 * 24 * 60 * 60 * 1000;
  const upcoming = meetings.filter((meeting) => meeting.status === 'scheduled' && meeting.start_time && new Date(meeting.start_time).getTime() >= now).sort((a, b) => new Date(a.start_time) - new Date(b.start_time));
  const recent = meetings.filter((meeting) => {
    if (meeting.status === 'scheduled' && meeting.start_time && new Date(meeting.start_time).getTime() >= now) return false;
    const timestamp = new Date(meeting.end_time || meeting.start_time || meeting.created_at || 0).getTime();
    return meeting.status === 'live' || (timestamp >= recentCutoff && timestamp <= now);
  }).sort((a, b) => new Date(b.end_time || b.start_time || b.created_at || 0) - new Date(a.end_time || a.start_time || a.created_at || 0));
  const pending = tasks.filter((task) => !['completed', 'cancelled'].includes(task.status)).sort((a, b) => new Date(a.due_at || '9999-12-31') - new Date(b.due_at || '9999-12-31'));
  document.querySelector('#stats').innerHTML = `<article class="stat-card"><span class="stat-icon">◌</span><div><p>Past 30 days</p><strong>${recent.length}</strong><small>Recent meetings</small></div></article><article class="stat-card"><span class="stat-icon">◷</span><div><p>On your calendar</p><strong>${upcoming.length}</strong><small>Upcoming meetings</small></div></article><article class="stat-card"><span class="stat-icon">✓</span><div><p>Follow through</p><strong>${pending.length}</strong><small>Open tasks</small></div></article><article class="stat-card"><span class="stat-icon">✦</span><div><p>Workspace</p><strong>AI</strong><small>Ready when you are</small></div></article>`;
  document.querySelector('#recentMeetings').innerHTML = recent.length ? recent.slice(0, 6).map(meetingCard).join('') : '<div class="empty-state"><h3>No recent meetings</h3><p>Meetings from the past 30 days will show here.</p><a class="text-button" href="meetings.html">View meeting history</a></div>';
  document.querySelector('#upcomingMeetings').innerHTML = upcoming.length ? `<div class="upcoming-list">${upcoming.slice(0, 4).map(upcomingCard).join('')}</div>` : '<div class="empty-state compact-empty"><h3>Your schedule is clear</h3><p>Upcoming meetings will appear here after they are scheduled.</p><a class="text-button" href="../meetings/create/index.html">Schedule a meeting</a></div>';
  document.querySelector('#pendingTasks').innerHTML = pending.length ? `<div class="task-list">${pending.slice(0, 4).map(taskCard).join('')}</div>` : '<div class="empty-state compact-empty"><h3>All caught up</h3><p>New follow-ups from your meetings will show up here.</p></div>';
  document.querySelector('#quickActions').innerHTML = '<a class="ai-action" href="#meetings"><span class="ai-icon">▤</span><span><b>Open a meeting whiteboard</b><small>Open a meeting workspace, then choose Whiteboard in the meeting toolbar.</small></span><span class="action-arrow">→</span></a><a class="ai-action" href="../ai/index.html"><span class="ai-icon">✦</span><span><b>Start an AI chat</b><small>Ask a question and continue from saved history.</small></span><span class="action-arrow">→</span></a><a class="ai-action" href="../chat/index.html"><span class="ai-icon">✉</span><span><b>Open messages</b><small>Chat privately or start a group conversation.</small></span><span class="action-arrow">→</span></a>';
  const params = new URLSearchParams(window.location.search);
  if (params.get('openSettings') === '1') openSettings();
}
function logout() { sessionStorage.removeItem(TOKEN_KEY); sessionStorage.removeItem('meetmind_user'); window.location.replace('../login/index.html'); }
function applyDashboardTheme(theme) {
  let selected = theme;
  if (!selected) {
    try { selected = localStorage.getItem('meetmind-theme') || localStorage.getItem('meetmind-room-theme') || 'light'; } catch { selected = 'light'; }
  }
  const dark = selected === 'dark';
  document.body.dataset.theme = dark ? 'dark' : 'light';
  const button = document.querySelector('[data-action="theme-toggle"]');
  if (button) {
    button.textContent = dark ? '☀' : '☾';
    button.setAttribute('aria-label', `Switch to ${dark ? 'light' : 'dark'} theme`);
    button.title = `Switch to ${dark ? 'light' : 'dark'} theme`;
  }
}
function handleAction(action) {
  if (action === 'logout') logout();
  if (action === 'settings-open') openSettings();
  if (action === 'close-settings') closeSettings();
  if (action === 'create-meeting') window.location.href = '../meetings/create/index.html';
  if (action === 'join-meeting') window.location.href = '../meetings/join/index.html';
  if (action === 'theme-toggle') {
    const theme = document.body.dataset.theme === 'dark' ? 'light' : 'dark';
    try {
      localStorage.setItem('meetmind-theme', theme);
      localStorage.setItem('meetmind-room-theme', theme);
    } catch { }
    applyDashboardTheme(theme);
  }
}
function openSettings() {
  const modal = document.querySelector('#settingsModal');
  const form = document.querySelector('#settingsForm');
  if (!modal || !form) return;
  for (const field of form.elements) {
    if (field.name) field.value = currentUser?.[field.name] ?? '';
  }
  settingsReturnFocus = document.activeElement;
  document.querySelector('#settingsState').textContent = 'Changes are saved to your account.';
  modal.classList.remove('hidden');
  form.elements.name?.focus();
}
function closeSettings() {
  const modal = document.querySelector('#settingsModal');
  if (!modal || modal.classList.contains('hidden')) return;
  modal.classList.add('hidden');
  if (settingsReturnFocus instanceof HTMLElement && settingsReturnFocus.isConnected) settingsReturnFocus.focus();
}
document.querySelector('#settingsModal')?.addEventListener('click', (event) => {
  if (event.target === event.currentTarget) closeSettings();
});
document.querySelector('#settingsForm')?.addEventListener('submit', async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  if (form.dataset.saving === 'true') return;
  form.dataset.saving = 'true';
  const button = form.querySelector('[type="submit"]');
  const state = document.querySelector('#settingsState');
  const payload = Object.fromEntries(new FormData(form));
  payload.username = payload.username.trim() || null;
  payload.profile_picture_url = payload.profile_picture_url.trim() || null;
  button.disabled = true;
  button.textContent = 'Saving…';
  state.textContent = 'Saving your profile…';
  try {
    const response = await fetch(`${API_URL}/api/auth/me`, {
      method: 'PATCH',
      headers: { ...authHeaders, 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const result = await response.json().catch(() => ({}));
    if (response.status === 401) {
      logout();
      return;
    }
    if (!response.ok) throw new Error(result.detail || 'Could not save your profile. Try again.');
    currentUser = result;
    try { sessionStorage.setItem('meetmind_user', JSON.stringify(result)); } catch { }
    document.querySelector('.profile-name')?.replaceChildren(document.createTextNode(result.name));
    document.querySelectorAll('.avatar-teal').forEach((avatar) => setProfileAvatar(avatar, result));
    document.querySelectorAll('.profile-summary b').forEach((label) => { label.textContent = result.name; });
    state.textContent = 'Your profile has been saved.';
  } catch (error) {
    state.textContent = error.message || 'Could not save your profile. Try again.';
  } finally {
    delete form.dataset.saving;
    button.disabled = false;
    button.textContent = 'Save changes';
  }
});
document.addEventListener('click', (event) => {
  const target = event.target.closest('[data-action]');
  if (target) {
    handleAction(target.dataset.action);
    if (target.dataset.action === 'profile') {
      const dropdown = document.querySelector('.profile-dropdown');
      const open = dropdown.classList.toggle('hidden') === false;
      target.setAttribute('aria-expanded', String(open));
    }
    if (target.dataset.action === 'toggle-menu') {
      const sidebar = document.querySelector('#sidebar');
      const mobile = window.matchMedia('(max-width: 680px)').matches;
      const open = mobile ? sidebar.classList.toggle('is-open') : document.querySelector('.dashboard-shell').classList.toggle('sidebar-collapsed');
      target.setAttribute('aria-expanded', String(open));
    }
  } else if (!event.target.closest('.profile-menu')) {
    document.querySelector('.profile-dropdown')?.classList.add('hidden');
  }
});
document.addEventListener('keydown', (event) => {
  if (event.key === 'Escape') {
    document.querySelector('.profile-dropdown')?.classList.add('hidden');
    closeSettings();
    document.querySelector('#sidebar')?.classList.remove('is-open');
  }
  const modal = document.querySelector('#settingsModal');
  if (event.key !== 'Tab' || !modal || modal.classList.contains('hidden')) return;
  const focusable = [...modal.querySelectorAll('a[href], button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex]:not([tabindex="-1"])')]
    .filter((element) => !element.hidden);
  if (!focusable.length) return;
  const first = focusable[0];
  const last = focusable[focusable.length - 1];
  if (event.shiftKey && document.activeElement === first) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault();
    first.focus();
  }
});
document.querySelector('#sidebar')?.addEventListener('click', (event) => {
  if (event.target.closest('a.nav-item') && window.matchMedia('(max-width: 680px)').matches) {
    document.querySelector('#sidebar').classList.remove('is-open');
    document.querySelector('.mobile-menu-button')?.setAttribute('aria-expanded', 'false');
  }
});
function updateActiveNav() {
  document.querySelectorAll('.nav-item').forEach((item) => item.classList.toggle('active', item.getAttribute('href') === 'index.html'));
}
window.addEventListener('hashchange', updateActiveNav);
async function load() {
  renderShell();
  try {
    const [userResponse, meetingsResponse] = await Promise.all([
      fetch(`${API_URL}/api/auth/me`, { headers: authHeaders }),
      fetch(`${API_URL}/api/meetings`, { headers: authHeaders }),
    ]);
    if (!meetingsResponse.ok) throw new Error('Unable to load meetings');
    if (userResponse.status === 401) throw new Error('Session expired');
    if (!userResponse.ok) throw new Error('Unable to load your profile');
    const meetings = await meetingsResponse.json();
    render(meetings, await userResponse.json(), []);
    document.querySelector('#dashboardLoadState')?.remove();
    updateActiveNav();
    // Tasks are secondary dashboard content. Render the page first and load them without
    // holding the main workspace behind one API request per historical meeting.
    const taskResponses = await Promise.allSettled(meetings.map((meeting) => fetch(`${API_URL}/api/meetings/${encodeURIComponent(meeting.id)}/tasks`, { headers: authHeaders }).then((response) => response.ok ? response.json() : [])));
    const tasks = taskResponses.flatMap((result, index) => result.status === 'fulfilled' ? result.value.map((task) => ({ ...task, meeting_id: meetings[index].id, meeting_title: meetings[index].title })) : []);
    const pending = tasks.filter((task) => !['completed', 'cancelled'].includes(task.status)).sort((a, b) => new Date(a.due_at || '9999-12-31') - new Date(b.due_at || '9999-12-31'));
    document.querySelector('#pendingTasks').innerHTML = pending.length ? `<div class="task-list">${pending.slice(0, 4).map(taskCard).join('')}</div>` : '<div class="empty-state compact-empty"><h3>All caught up</h3><p>New follow-ups from your meetings will show up here.</p></div>';
  } catch (error) {
    if (error.message === 'Session expired') {
      sessionStorage.removeItem(TOKEN_KEY);
      window.location.replace('../login/index.html');
      return;
    }
    const state = document.querySelector('#dashboardLoadState');
    if (state) state.textContent = `${error.message || 'Unable to load your workspace.'} Refresh to retry.`;
  }
}
load();
