const SECTION_API = window.MEETMIND_API_URL || ((['localhost','127.0.0.1'].includes(location.hostname)) ? `${location.protocol}//${location.hostname}:8000` : 'https://lucent-hqi0.onrender.com');
const SECTION_TOKEN = sessionStorage.getItem('meetmind_access_token');
const SECTION_HEADERS = { Authorization: `Bearer ${SECTION_TOKEN}` };
const SECTION_KIND = document.querySelector('[data-section]')?.dataset.section || 'meetings';
const SECTION_ITEMS = document.querySelector('#sectionItems');
let sectionMeetings = [];
let sectionItems = [];
const SECTION_ESC = (value = '') => String(value).replace(/[&<>"']/g, (character) => ({ '&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;' }[character]));
const SECTION_DATE = (value) => value ? new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' }).format(new Date(value)) : 'Date not set';
const SECTION_LINK = (meetingId) => `../meetings/detail.html?id=${encodeURIComponent(meetingId)}`;
const SECTION_NAV = `<div class="brand"><span class="brand-mark">✦</span><span>LUCENT</span></div><nav class="nav" aria-label="Primary navigation"><a class="nav-item" href="index.html"><span>◉</span>Dashboard</a><a class="nav-item" href="../chat/index.html"><span>✉</span>Messages</a><a class="nav-item" href="meetings.html"><span>◌</span>Meetings</a><a class="nav-item" href="meetings.html?open=whiteboard" title="Open a meeting workspace, then choose Whiteboard."><span>▧</span>Whiteboard</a><a class="nav-item" href="tasks.html"><span>✓</span>Tasks</a><a class="nav-item" href="notes.html"><span>▤</span>Notes</a><a class="nav-item" href="../ai/index.html"><span>✦</span>AI chat</a></nav><div class="sidebar-bottom"><a class="nav-item" href="index.html?openSettings=1"><span>⚙</span>Profile and settings</a><button class="logout-button" data-sign-out>Log out</button></div>`;
document.querySelector('#sidebar').innerHTML = SECTION_NAV;
if (SECTION_KIND === 'meetings' && new URLSearchParams(location.search).get('open') === 'whiteboard') {
  const notice = document.querySelector('#sectionContextNotice');
  if (notice) notice.hidden = false;
}
document.querySelector(`.section-page[data-section="${SECTION_KIND}"]`)?.setAttribute('aria-busy','true');
const whiteboardView = SECTION_KIND === 'meetings' && new URLSearchParams(location.search).get('open') === 'whiteboard';
document.querySelectorAll('.nav-item').forEach((link) => link.classList.toggle('active', whiteboardView
  ? link.getAttribute('href') === 'meetings.html?open=whiteboard'
  : link.getAttribute('href') === `${SECTION_KIND}.html`));
document.addEventListener('click', (event) => { if (event.target.closest('[data-sign-out]')) { sessionStorage.removeItem('meetmind_access_token'); sessionStorage.removeItem('meetmind_user'); location.replace('../login/index.html'); } });
function renderMeetings(meetings) {
  const filter = document.querySelector('#meetingFilter')?.value || 'all';
  const query = document.querySelector('#sectionSearch')?.value.trim().toLowerCase() || '';
  const now = Date.now();
  const visible = meetings.filter((meeting) => {
    const upcoming = meeting.status === 'scheduled' && meeting.start_time && new Date(meeting.start_time).getTime() >= now;
    return (filter === 'all' || (filter === 'upcoming' ? upcoming : !upcoming)) && `${meeting.title} ${meeting.meeting_type} ${meeting.status}`.toLowerCase().includes(query);
  }).sort((a,b) => {
    const au = a.status === 'scheduled' && a.start_time && new Date(a.start_time).getTime() >= now;
    const bu = b.status === 'scheduled' && b.start_time && new Date(b.start_time).getTime() >= now;
    if (au !== bu) return au ? -1 : 1;
    const aDate = new Date(au ? a.start_time : a.end_time || a.start_time || a.created_at).getTime();
    const bDate = new Date(bu ? b.start_time : b.end_time || b.start_time || b.created_at).getTime();
    return au ? aDate - bDate : bDate - aDate;
  });
  SECTION_ITEMS.className = 'section-cards meeting-grid';
  SECTION_ITEMS.innerHTML = visible.length ? visible.map((meeting) => `<article class="history-card"><span class="status-pill">${SECTION_ESC(meeting.status)}</span><h2>${SECTION_ESC(meeting.title)}</h2><div class="history-meta"><span>${SECTION_ESC(meeting.meeting_type)}</span><span>${SECTION_ESC(SECTION_DATE(meeting.start_time || meeting.created_at))}</span></div><a class="card-link" href="${SECTION_LINK(meeting.id)}">Open workspace →</a></article>`).join('') : '<div class="section-empty">No meetings match this view yet.</div>';
}
function renderTasks(tasks) {
  const filter = document.querySelector('#taskFilter')?.value || 'open';
  const query = document.querySelector('#sectionSearch')?.value.trim().toLowerCase() || '';
  const visible = tasks.filter((task) => (filter === 'all' || !['completed','cancelled'].includes(task.status)) && `${task.title} ${task.meeting_title} ${task.description || ''}`.toLowerCase().includes(query));
  SECTION_ITEMS.innerHTML = visible.length ? visible.map((task) => `<article class="task-page-card"><span class="task-priority">${SECTION_ESC(task.priority || 'normal')} · ${SECTION_ESC(task.status)}</span><h2>${SECTION_ESC(task.title)}</h2>${task.description ? `<p>${SECTION_ESC(task.description)}</p>` : ''}<div class="history-meta"><span>${SECTION_ESC(task.meeting_title)}</span>${task.due_at ? `<span>Due ${SECTION_ESC(SECTION_DATE(task.due_at))}</span>` : ''}</div><a class="card-link" href="${SECTION_LINK(task.meeting_id)}">Open meeting →</a></article>`).join('') : '<div class="section-empty">No tasks match this view.</div>';
}
function renderNotes(notes) {
  const query = document.querySelector('#sectionSearch')?.value.trim().toLowerCase() || '';
  const visible = notes.filter((note) => `${note.title || ''} ${note.content || ''} ${note.meeting_title}`.toLowerCase().includes(query));
  SECTION_ITEMS.innerHTML = visible.length ? visible.map((note) => `<article class="note-page-card"><span class="history-meta">${SECTION_ESC(note.meeting_title)} · ${SECTION_ESC(SECTION_DATE(note.updated_at || note.created_at))}</span><h2>${SECTION_ESC(note.title || 'Untitled note')}</h2><p class="note-content">${SECTION_ESC(note.content || '')}</p><a class="card-link" href="${SECTION_LINK(note.meeting_id)}">Open meeting →</a></article>`).join('') : '<div class="section-empty">No notes are available in this account yet.</div>';
}
async function loadSection() {
  try {
    const response = await fetch(`${SECTION_API}/api/meetings`, { headers: SECTION_HEADERS });
    if (response.status === 401) throw new Error('Your session expired. Sign in again to continue.');
    if (!response.ok) throw new Error('Unable to load your meetings.');
    const meetings = await response.json();
    sectionMeetings = meetings;
    if (SECTION_KIND === 'meetings') return renderMeetings(meetings);
    sectionItems = [];
    const path = SECTION_KIND === 'tasks' ? 'tasks' : 'notes';
    for (let offset = 0; offset < meetings.length; offset += 6) {
      const batch = meetings.slice(offset, offset + 6);
      const resources = await Promise.allSettled(batch.map(async (meeting) => {
        const result = await fetch(`${SECTION_API}/api/meetings/${encodeURIComponent(meeting.id)}/${path}`, { headers: SECTION_HEADERS });
        if (!result.ok) return [];
        return (await result.json()).map((item) => ({ ...item, meeting_id: meeting.id, meeting_title: meeting.title }));
      }));
      sectionItems.push(...resources.flatMap((result) => result.status === 'fulfilled' ? result.value : []));
      if (SECTION_KIND === 'tasks') renderTasks(sectionItems);
      else renderNotes(sectionItems);
    }
    if (!meetings.length) {
      if (SECTION_KIND === 'tasks') renderTasks(sectionItems);
      else renderNotes(sectionItems);
    }
  } catch (error) {
    SECTION_ITEMS.innerHTML = `<div class="section-error">${SECTION_ESC(error.message)}<br/><a href="../login/index.html">Sign in again</a></div>`;
  } finally {
    document.querySelector('.section-page')?.setAttribute('aria-busy','false');
  }
}
document.querySelector('#sectionSearch')?.addEventListener('input', () => {
  if (SECTION_KIND === 'meetings') renderMeetings(sectionMeetings);
  if (SECTION_KIND === 'tasks') renderTasks(sectionItems);
  if (SECTION_KIND === 'notes') renderNotes(sectionItems);
});
document.querySelector('#meetingFilter')?.addEventListener('change', () => renderMeetings(sectionMeetings));
document.querySelector('#taskFilter')?.addEventListener('change', () => renderTasks(sectionItems));
loadSection();
