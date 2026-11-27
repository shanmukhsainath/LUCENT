const API_URL = window.MEETMIND_API_URL || ((window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1') ? `${window.location.protocol}//${window.location.hostname}:8000` : 'https://lucent-hqi0.onrender.com');
const TOKEN_KEY = 'meetmind_access_token';
const token = sessionStorage.getItem(TOKEN_KEY);
const loginPath = window.location.pathname.includes('/meetings/create/') || window.location.pathname.includes('/meetings/join/')
  ? '../../login/index.html' : '../login/index.html';
const detailPath = window.location.pathname.includes('/meetings/create/') || window.location.pathname.includes('/meetings/join/')
  ? '../../meetings/detail.html' : 'detail.html';
const joinPath = window.location.pathname.includes('/meetings/create/')
  ? '../../meetings/join/index.html' : 'join/index.html';
if (!token) window.location.replace(loginPath);
const headers = { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' };
let joinPollTimer;
let joinPollInProgress = false;

function showError(message) { const node = document.querySelector('#formError'); node.textContent = message; node.classList.add('visible'); }
function clearError() { document.querySelector('#formError')?.classList.remove('visible'); }
function setLoading(button, loading, label) { button.disabled = loading; button.textContent = loading ? 'Please wait...' : label; }
function formatDate(value) { return value ? new Intl.DateTimeFormat('en', { dateStyle: 'medium', timeStyle: 'short' }).format(new Date(value)) : 'Not scheduled'; }
function handleUnauthorized(response) { if (response.status === 401) { sessionStorage.removeItem(TOKEN_KEY); window.location.replace(loginPath); return true; } return false; }

async function createMeeting(event) {
  event.preventDefault(); clearError();
  const form = event.currentTarget; const button = form.querySelector('button[type="submit"]');
  setLoading(button, true, 'Create meeting →');
  const values = Object.fromEntries(new FormData(form));
  try {
    const response = await fetch(`${API_URL}/api/meetings`, { method: 'POST', headers, body: JSON.stringify({ ...values, start_time: values.start_time || null, end_time: values.end_time || null }) });
    if (handleUnauthorized(response)) return;
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || 'Unable to create meeting.');
    showMeetingConfirmation(data);
  } catch (error) { showError(error.message); setLoading(button, false, 'Create meeting →'); }
}
function showMeetingConfirmation(meeting) {
  const formCard = document.querySelector('.form-card');
  const isLiveStream = meeting.meeting_type === 'broadcast';
  const roomLabel = isLiveStream ? 'stream' : 'meeting';
  const linkUrl = new URL(joinPath, window.MEETMIND_PUBLIC_URL || window.location.href);
  linkUrl.searchParams.set('id', meeting.id);
  const link = linkUrl.toString();
  const startUrl = new URL(detailPath, window.MEETMIND_PUBLIC_URL || window.location.href);
  startUrl.searchParams.set('id', meeting.id);
  formCard.innerHTML = `<section class="confirmation-card" aria-labelledby="confirmationTitle"><p class="eyebrow">${isLiveStream ? 'LIVE STREAM CREATED' : 'MEETING CREATED'}</p><h2 id="confirmationTitle">Your ${roomLabel} is ready!</h2><p class="muted">Share the access link with your audience, then open the room to start the ${roomLabel}.</p><dl class="meeting-details"><div><dt>Title</dt><dd>${escapeHtml(meeting.title)}</dd></div><div><dt>${isLiveStream ? 'Stream' : 'Meeting'} ID</dt><dd>${escapeHtml(meeting.id)}</dd></div><div><dt>Access link</dt><dd><a href="${escapeHtml(link)}">${escapeHtml(link)}</a></dd></div></dl><div class="confirmation-actions"><button class="button button-secondary" type="button" data-copy-value="${escapeHtml(meeting.id)}">Copy ${isLiveStream ? 'stream' : 'meeting'} ID</button><button class="button button-secondary" type="button" data-copy-value="${escapeHtml(link)}">Copy access link</button><a class="button button-primary" href="${escapeHtml(startUrl.toString())}">Open ${isLiveStream ? 'stream' : 'meeting'}</a><a class="back-link" href="../../dashboard/index.html">Back to dashboard</a></div><p class="form-error" id="copyError" role="alert"></p></section>`;
  formCard.addEventListener('click', async (event) => {
    const button = event.target.closest('[data-copy-value]');
    if (!button) return;
    try {
      await navigator.clipboard.writeText(button.dataset.copyValue);
      button.textContent = button.dataset.copyValue === meeting.id ? 'Meeting ID copied.' : 'Meeting link copied.';
    } catch {
      const error = document.querySelector('#copyError');
      error.textContent = 'Clipboard access was denied. Copy the value manually.';
      error.classList.add('visible');
    }
    const requestedMeetingId = new URLSearchParams(window.location.search).get('id');
    const meetingIdInput = document.querySelector('#meeting_id');
    if (requestedMeetingId && meetingIdInput) meetingIdInput.value = requestedMeetingId;
  });
}
function escapeHtml(value = '') { return String(value).replace(/[&<>'"]/g, (character) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;' }[character])); }

async function joinMeeting(event) {
  event.preventDefault(); clearError();
  const form = event.currentTarget; const button = form.querySelector('button[type="submit"]');
  setLoading(button, true, 'Joining meeting →');
  window.clearInterval(joinPollTimer);
  const values = Object.fromEntries(new FormData(form));
  try {
    const meetingId = values.meeting_id.trim();
    const response = await fetch(`${API_URL}/api/meetings/${encodeURIComponent(meetingId)}/join`, { method: 'POST', headers, body: JSON.stringify({ role: values.role }) });
    if (handleUnauthorized(response)) return;
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || 'Unable to join meeting.');
    if (data.status === 'admitted') {
      window.location.href = `${detailPath}?id=${encodeURIComponent(data.meeting_id)}`;
      return;
    }
    if (data.status === 'pending') {
      button.disabled = true;
      button.textContent = 'Request sent';
      setJoinStatus('Your request was sent. Waiting for the host to approve it.');
      startJoinRequestPolling(meetingId, button);
      return;
    }
    throw new Error('The meeting returned an unexpected access status.');
  } catch (error) { showError(error.message); setLoading(button, false, 'Request to join →'); }
}
function setJoinStatus(message) {
  const status = document.querySelector('#joinStatus');
  if (status) status.textContent = message;
}
function startJoinRequestPolling(meetingId, button) {
  joinPollTimer = window.setInterval(async () => {
    if (joinPollInProgress) return;
    joinPollInProgress = true;
    try {
      const response = await fetch(
        `${API_URL}/api/meetings/${encodeURIComponent(meetingId)}/join-request`,
        { headers },
      );
      if (handleUnauthorized(response)) {
        window.clearInterval(joinPollTimer);
        return;
      }
      const data = await response.json().catch(() => ({}));
      if (response.status === 410) {
        window.clearInterval(joinPollTimer);
        button.disabled = true;
        button.textContent = 'Meeting ended';
        setJoinStatus(data.detail || 'This meeting is no longer available.');
        return;
      }
      if (!response.ok) throw new Error(data.detail || 'Unable to check the join request.');
      if (data.status === 'admitted') {
        window.clearInterval(joinPollTimer);
        setJoinStatus('The host approved your request. Opening the meeting...');
        window.location.href = `${detailPath}?id=${encodeURIComponent(data.meeting_id)}`;
      } else if (data.status === 'rejected') {
        window.clearInterval(joinPollTimer);
        button.disabled = false;
        button.textContent = 'Request again →';
        setJoinStatus('The host declined this request. You can request access again.');
      }
    } catch {
      setJoinStatus('Waiting for the host. Connection lost temporarily; retrying...');
    } finally {
      joinPollInProgress = false;
    }
  }, 2500);
}

async function loadMeeting() {
  const meetingId = new URLSearchParams(window.location.search).get('id');
  if (!meetingId) { showError('No meeting ID was provided.'); return; }
  try {
    const response = await fetch(`${API_URL}/api/meetings/${encodeURIComponent(meetingId)}`, { headers });
    if (handleUnauthorized(response)) return;
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || 'Meeting not found or you do not have access.');
    document.querySelector('#detailContent').innerHTML = `<div class="detail-header"><div><p class="eyebrow">MEETING WORKSPACE</p><h1>${escapeHtml(data.title)}</h1><p>${escapeHtml(data.meeting_type)} · ${escapeHtml(data.language.toUpperCase())} · ${escapeHtml(formatDate(data.start_time))}</p></div><span class="status">${escapeHtml(data.status)}</span></div><div class="detail-grid"><section class="detail-section"><p class="eyebrow">ABOUT THIS MEETING</p><h2>${escapeHtml(data.description || 'No description provided.')}</h2><p>The meeting workspace is ready.</p></section><section class="detail-section"><p class="eyebrow">PARTICIPANTS · ${data.participants.length}</p><div class="participant-list">${data.participants.map((participant) => `<div class="participant"><span><b>${escapeHtml(participant.name || 'MeetMind user')}</b><small>${participant.joined_at ? 'Joined' : 'Invited'}</small></span><span class="role">${escapeHtml(participant.role)}</span></div>`).join('')}</div><div class="detail-actions"><button class="button button-secondary" id="leaveButton">Leave meeting</button><a class="button button-primary" href="../dashboard/index.html">Back to dashboard</a></div></section></div>`;
    document.querySelector('#leaveButton').addEventListener('click', () => leaveMeeting(meetingId));
  } catch (error) {
    const errorNode = document.createElement('div');
    errorNode.className = 'empty-workspace';
    errorNode.textContent = error.message;
    document.querySelector('#detailContent').replaceChildren(errorNode);
  }
}
async function leaveMeeting(meetingId) {
  const response = await fetch(`${API_URL}/api/meetings/${encodeURIComponent(meetingId)}/leave`, { method: 'POST', headers });
  if (handleUnauthorized(response)) return;
  if (response.ok) window.location.href = '../dashboard/index.html';
}
window.MeetingPage = { createMeeting, joinMeeting, loadMeeting };
window.addEventListener('pagehide', () => window.clearInterval(joinPollTimer), { once: true });
