const API_URL = window.MEETMIND_API_URL || ((window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1') ? `${window.location.protocol}//${window.location.hostname}:8000` : 'https://lucent-hqi0.onrender.com');
const TOKEN_KEY = 'meetmind_access_token';
const token = sessionStorage.getItem(TOKEN_KEY);
if (!token) window.location.replace('../login/index.html');
const authHeaders = { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' };
const chatShell = document.querySelector('.chat-shell');
const conversationList = document.querySelector('#conversationList');
const messageList = document.querySelector('#messageList');
const messageInput = document.querySelector('#messageInput');
const sendButton = document.querySelector('#sendButton');
const dialog = document.querySelector('#newConversationDialog');
const selectedUsers = new Map();
let currentUser;
let conversations = [];
let connections = [];
let connectionRequests = [];
let blockedUsers = [];
let activeChatView = 'chats';
let activeConversation;
let socket;
let socketGeneration = 0;
let reconnectDelay = 1000;
let reconnectTimer;
let heartbeatTimer;
let typingTimer;
let isTyping = false;
let searchTimer;
let searchGeneration = 0;
let isSending = false;
let pendingAttachment = null;
const deliveryState = new Map();
const readAtByUser = new Map();

function escapeHtml(value = '') {
  return String(value).replace(/[&<>'"]/g, (character) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;',
  }[character]));
}

function conversationName(conversation) {
  if (conversation.kind === 'group') return conversation.title || 'Group conversation';
  return conversation.participants.find((participant) => participant.user_id !== currentUser?.id)?.display_name
    || conversation.participants.find((participant) => participant.user_id !== currentUser?.id)?.name
    || 'Private conversation';
}

function initials(name = '') {
  return name.split(/\s+/).filter(Boolean).slice(0, 2).map((part) => part[0]).join('').toUpperCase() || '✦';
}

function safePhoto(value) {
  try { const url = new URL(value); return ['https:', 'http:'].includes(url.protocol) ? url.href : ''; } catch { return ''; }
}
function setAvatar(element, person, fallbackName) {
  const photo = safePhoto(person?.profile_picture_url);
  if (photo) { element.innerHTML = `<img alt="" src="${escapeHtml(photo)}"/>`; element.setAttribute('aria-label', fallbackName); }
  else element.textContent = initials(fallbackName);
}

function messageTime(value) {
  return new Intl.DateTimeFormat(undefined, { hour: 'numeric', minute: '2-digit' }).format(new Date(value));
}

async function request(path, options = {}) {
  const response = await fetch(`${API_URL}${path}`, {
    ...options,
    headers: { ...authHeaders, ...(options.headers || {}) },
  });
  if (response.status === 401) {
    sessionStorage.removeItem(TOKEN_KEY);
    window.location.replace('../login/index.html');
    throw new Error('Your session expired.');
  }
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.detail || `Request failed (HTTP ${response.status}).`);
  }
  if (response.status === 204) return null;
  return response.json();
}

function renderConversations() {
  const filter = document.querySelector('#conversationFilter').value.trim().toLowerCase();
  const visible = conversations.filter((conversation) => (activeChatView !== 'groups' || conversation.kind === 'group') && conversationName(conversation).toLowerCase().includes(filter));
  conversationList.replaceChildren();
  if (!visible.length) {
    const empty = document.createElement('p');
    empty.className = 'chat-error';
    empty.textContent = filter ? 'No matching conversations.' : 'No conversations yet. Start one with ＋.';
    conversationList.append(empty);
    return;
  }
  for (const conversation of visible) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = `conversation-item${conversation.id === activeConversation?.id ? ' active' : ''}`;
    button.dataset.conversationId = conversation.id;
    const avatar = document.createElement('span');
    avatar.className = 'conversation-avatar';
    const peer = conversation.participants.find((participant) => participant.user_id !== currentUser?.id);
    setAvatar(avatar, peer, conversationName(conversation));
    const copy = document.createElement('span');
    copy.className = 'conversation-copy';
    const title = document.createElement('strong');
    title.textContent = conversationName(conversation);
    const detail = document.createElement('small');
    detail.textContent = conversation.unread_count ? `${conversation.unread_count} unread · ${conversation.kind === 'group' ? `${conversation.participants.length} members` : 'Private chat'}` : conversation.kind === 'group'
      ? `${conversation.participants.length} members`
      : 'Private conversation';
    copy.append(title, detail);
    button.append(avatar, copy);
    button.addEventListener('click', () => void openConversation(conversation));
    conversationList.append(button);
  }
}

function renderRequests() {
  const list = document.querySelector('#requestList');
  const incoming = connectionRequests.filter((row) => row.direction === 'incoming');
  document.querySelector('#requestCount').textContent = incoming.length ? `(${incoming.length})` : '';
  list.replaceChildren();
  if (activeChatView === 'blocked') {
    if (!blockedUsers.length) { list.innerHTML = '<p class="chat-error">No blocked accounts.</p>'; return; }
    for (const user of blockedUsers) {
      const item = document.createElement('article'); item.className = 'request-card';
      const label = document.createElement('strong'); label.textContent = user.display_name || user.name;
      const unblock = document.createElement('button'); unblock.type = 'button'; unblock.textContent = 'Unblock';
      unblock.addEventListener('click', async () => { try { await request(`/api/chat/users/${user.id}/block`, { method: 'DELETE' }); await loadConversations(); } catch (error) { showError(error.message); } });
      item.append(label, unblock); list.append(item);
    }
    return;
  }
  if (!connectionRequests.length) { list.innerHTML = '<p class="chat-error">No pending requests.</p>'; return; }
  for (const row of connectionRequests) {
    const item = document.createElement('article'); item.className = 'request-card';
    const title = document.createElement('strong'); title.textContent = row.user.display_name || row.user.name;
    const user = document.createElement('small'); user.textContent = row.user.username ? `@${row.user.username}` : 'MeetMind member';
    item.append(title, user);
    const actions = document.createElement('div'); actions.className = 'request-actions';
    if (row.direction === 'incoming') {
      for (const decision of ['accept', 'reject']) {
        const button = document.createElement('button'); button.type = 'button'; button.textContent = decision === 'accept' ? 'Accept' : 'Decline';
        button.addEventListener('click', async () => { try { await request(`/api/chat/requests/${row.id}/${decision}`, { method: 'POST' }); await loadConversations(); } catch (error) { showError(error.message); } }); actions.append(button);
      }
    } else {
      const cancel = document.createElement('button'); cancel.type = 'button'; cancel.textContent = 'Cancel';
      cancel.addEventListener('click', async () => { try { await request(`/api/chat/requests/${row.id}`, { method: 'DELETE' }); await loadConversations(); } catch (error) { showError(error.message); } }); actions.append(cancel);
    }
    item.append(actions); list.append(item);
  }
}

function renderMessages(messages) {
  messageList.replaceChildren();
  if (!messages.length) {
    const empty = document.createElement('div');
    empty.className = 'chat-empty';
    empty.innerHTML = '<span>✦</span><h2>Start the conversation.</h2><p>Your messages are only visible to its participants.</p>';
    messageList.append(empty);
    return;
  }
  messages.forEach(appendMessage);
  messageList.scrollTop = messageList.scrollHeight;
}

function appendMessage(message) {
  if (messageList.querySelector(`[data-message-id="${CSS.escape(message.id)}"]`)) return;
  messageList.querySelector('.chat-empty')?.remove();
  const own = message.sender_id === currentUser.id;
  const article = document.createElement('article');
  article.className = `message${own ? ' own' : ''}`;
  article.dataset.messageId = message.id;
  const meta = document.createElement('div');
  meta.className = 'message-meta';
  const sender = document.createElement('strong');
  sender.textContent = own ? 'You' : message.sender_name;
  const time = document.createElement('time');
  time.dateTime = message.created_at;
  time.textContent = messageTime(message.created_at);
  const content = document.createElement('p');
  content.className = 'message-body';
  content.textContent = message.content;
  meta.append(sender, time);
  article.append(meta, content);
  if (message.attachment_data) {
    const link = document.createElement('a');
    link.className = 'message-attachment'; link.href = message.attachment_data; link.download = message.attachment_name || 'attachment';
    link.textContent = `📎 ${message.attachment_name || 'Download attachment'}`;
    link.rel = 'noopener';
    if (message.attachment_mime?.startsWith('image/')) { const image = document.createElement('img'); image.src = message.attachment_data; image.alt = message.attachment_name || 'Shared image'; image.loading = 'lazy'; link.replaceChildren(image, document.createTextNode(message.attachment_name || 'Image')); }
    article.append(link);
  }
  if (message.reply_to_id) { const reply = document.createElement('small'); reply.className = 'reply-reference'; reply.textContent = '↪ Reply'; article.insertBefore(reply, content); }
  if (own && !message.is_deleted) {
    const actions = document.createElement('div'); actions.className = 'message-actions';
    for (const actionName of ['Reply', 'Edit', 'Delete']) {
      const action = document.createElement('button'); action.type = 'button'; action.textContent = actionName;
      action.addEventListener('click', () => void handleMessageAction(actionName.toLowerCase(), message)); actions.append(action);
    }
    article.append(actions);
  }
  if (own) {
    const receipt = document.createElement('small'); receipt.className = 'message-receipt';
    const peerReadAt = [...readAtByUser.values()].sort().pop();
    receipt.textContent = peerReadAt && new Date(message.created_at) <= new Date(peerReadAt) ? `Read ${messageTime(peerReadAt)}` : deliveryState.get(message.id) ? 'Delivered' : 'Sent';
    article.append(receipt);
  }
  messageList.append(article);
  messageList.scrollTop = messageList.scrollHeight;
}

let replyTargetId = null;
async function handleMessageAction(action, message) {
  if (action === 'reply') { replyTargetId = message.id; messageInput.placeholder = `Replying to: ${message.content.slice(0, 60)}`; messageInput.focus(); return; }
  if (action === 'edit') {
    const content = window.prompt('Edit message', message.content);
    if (!content?.trim()) return;
    try { const updated = await request(`/api/chat/conversations/${activeConversation.id}/messages/${message.id}`, { method: 'PATCH', body: JSON.stringify({ content }) }); updateMessage(updated); }
    catch (error) { showError(error.message); }
    return;
  }
  if (action === 'delete' && window.confirm('Delete this message?')) {
    try { await request(`/api/chat/conversations/${activeConversation.id}/messages/${message.id}`, { method: 'DELETE' }); deleteMessageLocally(message.id); }
    catch (error) { showError(error.message); }
  }
}

function setConnectionStatus(state, label) {
  const element = document.querySelector('#connectionState');
  element.dataset.state = state;
  element.textContent = label;
}

function closeSocket() {
  socketGeneration += 1;
  clearTimeout(reconnectTimer);
  clearInterval(heartbeatTimer);
  isTyping = false;
  if (socket) {
    socket.onclose = null;
    socket.close();
  }
  socket = null;
}

function connectSocket() {
  if (!activeConversation) return;
  clearTimeout(reconnectTimer);
  const generation = socketGeneration;
  const socketUrl = new URL(`/ws/chat/${encodeURIComponent(activeConversation.id)}`, API_URL);
  socketUrl.protocol = socketUrl.protocol === 'https:' ? 'wss:' : 'ws:';
  const connection = new WebSocket(socketUrl, ['meetmind-chat', `bearer.${token}`]);
  socket = connection;
  setConnectionStatus('connecting', 'Connecting…');
  connection.onopen = () => {
    if (generation !== socketGeneration || connection !== socket) {
      connection.close();
      return;
    }
    reconnectDelay = 1000;
    isTyping = false;
    setConnectionStatus('online', 'Live');
    heartbeatTimer = window.setInterval(() => {
      if (connection.readyState === WebSocket.OPEN) connection.send(JSON.stringify({ type: 'PING' }));
    }, 20000);
  };
  connection.onmessage = (event) => {
    if (generation !== socketGeneration || connection !== socket) return;
    let message;
    try {
      message = JSON.parse(event.data);
    } catch {
      return;
    }
    if (message.type === 'MESSAGE_CREATED' && message.payload.conversation_id === activeConversation.id) {
      appendMessage(message.payload);
      void markConversationRead(activeConversation.id);
    } else if (message.type === 'MESSAGE_UPDATED') {
      updateMessage(message.payload);
    } else if (message.type === 'MESSAGE_DELETED') {
      deleteMessageLocally(message.payload.id);
    } else if (message.type === 'MESSAGE_DELIVERY') {
      deliveryState.set(message.payload.id, Boolean(message.payload.delivered));
      const article = messageList.querySelector(`[data-message-id="${CSS.escape(message.payload.id)}"]`);
      const receipt = article?.querySelector('.message-receipt');
      if (receipt && message.payload.delivered) receipt.textContent = 'Delivered';
    } else if (message.type === 'READ_RECEIPT') {
      updateReadIndicators(message.payload.user_id, message.payload.read_at);
    } else if (message.type === 'PRESENCE') {
      if (activeConversation?.participants.some((person) => person.user_id === message.payload.user_id)) {
        document.querySelector('#conversationSubtitle').textContent = message.payload.online ? 'Online' : 'Offline';
      }
    } else if (message.type === 'TYPING' && message.payload.user_id !== currentUser.id) {
      document.querySelector('#typingIndicator').textContent = message.payload.active
        ? `${message.payload.name} is typing…`
        : '';
      clearTimeout(typingTimer);
      if (message.payload.active) typingTimer = window.setTimeout(() => {
        document.querySelector('#typingIndicator').textContent = '';
      }, 3000);
    } else if (message.type === 'ERROR') {
      showError(message.payload.message || 'Chat connection error.');
    }
  };
  connection.onclose = () => {
    if (generation !== socketGeneration || connection !== socket || !activeConversation) return;
    clearInterval(heartbeatTimer);
    socket = null;
    isTyping = false;
    setConnectionStatus('connecting', 'Reconnecting…');
    reconnectTimer = window.setTimeout(() => {
      if (generation === socketGeneration) connectSocket();
    }, reconnectDelay);
    reconnectDelay = Math.min(reconnectDelay * 2, 10000);
  };
  connection.onerror = () => setConnectionStatus('connecting', 'Connection issue');
}

function updateMessage(message) {
  const article = messageList.querySelector(`[data-message-id="${CSS.escape(message.id)}"]`);
  if (article) { const body = article.querySelector('.message-body'); if (body) body.textContent = message.content; }
}
function deleteMessageLocally(id) {
  const article = messageList.querySelector(`[data-message-id="${CSS.escape(id)}"]`);
  if (article) { const body = article.querySelector('.message-body'); if (body) body.textContent = 'This message was deleted.'; article.querySelector('.message-attachment')?.remove(); article.querySelector('.message-actions')?.remove(); }
}
function updateReadIndicators(userId, readAt) {
  readAtByUser.set(userId, readAt);
  if (activeConversation?.participants.some((person) => person.user_id === userId)) {
    for (const article of messageList.querySelectorAll('.message.own')) {
      const time = new Date(article.querySelector('time')?.dateTime || 0);
      const receipt = article.querySelector('.message-receipt');
      if (receipt && time <= new Date(readAt)) receipt.textContent = `Read ${messageTime(readAt)}`;
    }
  }
}

async function markConversationRead(conversationId) {
  try {
    await request(`/api/chat/conversations/${encodeURIComponent(conversationId)}/read`, { method: 'POST' });
    const conversation = conversations.find((item) => item.id === conversationId);
    if (conversation) conversation.unread_count = 0;
    if (activeConversation?.id === conversationId) activeConversation.unread_count = 0;
    renderConversations();
  } catch (error) {
    showError(error.message);
  }
}

async function openConversation(conversation) {
  closeSocket();
  activeConversation = conversation;
  renderConversations();
  chatShell.classList.add('has-active');
  document.querySelector('#conversationTitle').textContent = conversationName(conversation);
  const members = conversation.participants.map((participant) => participant.display_name || participant.name);
  document.querySelector('#conversationSubtitle').textContent = conversation.kind === 'group'
    ? members.join(' · ')
    : 'Private conversation';
  const peer = conversation.participants.find((participant) => participant.user_id !== currentUser.id);
  readAtByUser.clear();
  if (peer?.last_read_at) readAtByUser.set(peer.user_id, peer.last_read_at);
  setAvatar(document.querySelector('#conversationAvatar'), peer, conversationName(conversation));
  if (conversation.kind === 'direct') document.querySelector('#conversationSubtitle').textContent = peer?.is_online ? 'Online' : 'Offline';
  document.querySelector('#meetingButton').disabled = conversation.kind !== 'direct';
  const blockButton = document.querySelector('#blockButton');
  blockButton.hidden = conversation.kind !== 'direct';
  blockButton.textContent = blockedUsers.some((user) => user.id === peer?.user_id) ? 'Unblock' : 'Block';
  document.querySelector('#typingIndicator').textContent = '';
  messageInput.disabled = false;
  sendButton.disabled = false;
  setConnectionStatus('connecting', 'Loading…');
  try {
    const messages = await request(`/api/chat/conversations/${encodeURIComponent(conversation.id)}/messages`);
    if (activeConversation?.id !== conversation.id) return;
    renderMessages(messages);
    await markConversationRead(conversation.id);
    connectSocket();
  } catch (error) {
    showError(error.message);
    setConnectionStatus('offline', 'Offline');
  }
}

function showError(message = '') {
  document.querySelector('#chatError').textContent = message;
}

async function loadConversations() {
  const [loadedConversations, loadedConnections, loadedRequests, loadedBlocked] = await Promise.all([
    request('/api/chat/conversations'), request('/api/chat/connections'), request('/api/chat/requests'), request('/api/chat/blocks'),
  ]);
  conversations = loadedConversations;
  connections = loadedConnections;
  connectionRequests = loadedRequests;
  blockedUsers = loadedBlocked;
  renderConversations();
  renderRequests();
  if (activeConversation) {
    const updated = conversations.find((conversation) => conversation.id === activeConversation.id);
    if (updated) activeConversation = updated;
  }
}

function renderUserResults(users) {
  const results = document.querySelector('#userSearchResults');
  results.replaceChildren();
  for (const user of users) {
    if (selectedUsers.has(user.id)) continue;
    const row = document.createElement('div'); row.className = 'user-result';
    const title = document.createElement('span');
    title.innerHTML = `<strong>${escapeHtml(user.display_name || user.name)}</strong><small>${escapeHtml(user.username ? `@${user.username}` : 'MeetMind member')}</small>`;
    const action = document.createElement('button'); action.type = 'button';
    const connected = connections.some((person) => person.id === user.id);
    const pending = connectionRequests.some((requestRow) => requestRow.user.id === user.id);
    action.textContent = connected ? 'Add to chat' : pending ? 'Pending' : 'Connect'; action.disabled = pending;
    action.addEventListener('click', async () => {
      try {
        if (!connected) { await request('/api/chat/requests', { method: 'POST', body: JSON.stringify({ user_id: user.id }) }); await loadConversations(); renderUserResults(users); return; }
        selectedUsers.set(user.id, user); renderSelectedUsers(); renderUserResults(users);
      } catch (error) { document.querySelector('#dialogError').textContent = error.message; }
    });
    row.append(action, title); results.append(row);
  }
}

function renderSelectedUsers() {
  const container = document.querySelector('#selectedUsers');
  container.replaceChildren();
  for (const user of selectedUsers.values()) {
    const chip = document.createElement('span');
    chip.className = 'selected-user';
    chip.innerHTML = `${escapeHtml(user.display_name || user.name)} <button type="button" aria-label="Remove ${escapeHtml(user.name)}">×</button>`;
    chip.querySelector('button').addEventListener('click', () => {
      selectedUsers.delete(user.id);
      renderSelectedUsers();
      const query = document.querySelector('#userSearch').value.trim();
      if (query.length >= 2) void searchUsers(query);
    });
    container.append(chip);
  }
  const createButton = document.querySelector('#createConversationButton');
  createButton.disabled = selectedUsers.size === 0;
  document.querySelector('#groupTitle').disabled = selectedUsers.size < 2;
}

async function searchUsers(query) {
  const generation = ++searchGeneration;
  try {
    const users = await request(`/api/chat/users?query=${encodeURIComponent(query)}`);
    if (generation === searchGeneration) renderUserResults(users);
  } catch (error) {
    document.querySelector('#dialogError').textContent = error.message;
  }
}

async function createConversation() {
  const title = document.querySelector('#groupTitle').value.trim();
  if (selectedUsers.size > 1 && !title) {
    document.querySelector('#dialogError').textContent = 'Add a name for your group conversation.';
    return;
  }
  const button = document.querySelector('#createConversationButton');
  button.disabled = true;
  document.querySelector('#dialogError').textContent = '';
  try {
    const conversation = await request('/api/chat/conversations', {
      method: 'POST',
      body: JSON.stringify({ participant_ids: [...selectedUsers.keys()], title: title || null }),
    });
    dialog.close();
    selectedUsers.clear();
    document.querySelector('#userSearch').value = '';
    document.querySelector('#groupTitle').value = '';
    document.querySelector('#userSearchResults').replaceChildren();
    renderSelectedUsers();
    await loadConversations();
    const saved = conversations.find((item) => item.id === conversation.id) || conversation;
    await openConversation(saved);
  } catch (error) {
    document.querySelector('#dialogError').textContent = error.message;
  } finally {
    button.disabled = selectedUsers.size === 0;
  }
}

async function sendMessage(event) {
  event.preventDefault();
  if (!activeConversation || isSending) return;
  const content = messageInput.value.trim();
  if (!content && !pendingAttachment) return;
  isSending = true;
  sendButton.disabled = true;
  showError('');
  try {
    const message = await request(`/api/chat/conversations/${encodeURIComponent(activeConversation.id)}/messages`, {
      method: 'POST',
      body: JSON.stringify({ content, reply_to_id: replyTargetId, ...(pendingAttachment || {}) }),
    });
    appendMessage(message);
    messageInput.value = '';
    pendingAttachment = null;
    document.querySelector('#attachmentName').textContent = '';
    document.querySelector('#attachmentInput').value = '';
    replyTargetId = null;
    messageInput.placeholder = 'Write a message...';
    await loadConversations();
    renderConversations();
  } catch (error) {
    showError(error.message);
  } finally {
    isSending = false;
    sendButton.disabled = !activeConversation;
    messageInput.focus();
  }
}

function sendTyping(active) {
  if (socket?.readyState !== WebSocket.OPEN) return;
  if (active === isTyping) return;
  isTyping = active;
  socket.send(JSON.stringify({ type: 'TYPING', payload: { active } }));
}

document.querySelector('#newConversationButton').addEventListener('click', () => {
  document.querySelector('#dialogError').textContent = '';
  dialog.showModal();
  document.querySelector('#userSearch').focus();
});
document.querySelector('#createConversationButton').addEventListener('click', () => void createConversation());
document.querySelector('#messageForm').addEventListener('submit', (event) => void sendMessage(event));
document.querySelector('#emojiButton').addEventListener('click', () => { messageInput.value += '😊'; messageInput.focus(); });
document.querySelector('#attachmentInput').addEventListener('change', async (event) => {
  const file = event.target.files?.[0];
  if (!file) return;
  if (file.size > 1_000_000) { showError('Choose a file smaller than 1 MB.'); event.target.value = ''; return; }
  try {
    const data = await new Promise((resolve, reject) => { const reader = new FileReader(); reader.onload = () => resolve(reader.result); reader.onerror = reject; reader.readAsDataURL(file); });
    pendingAttachment = { attachment_name: file.name, attachment_mime: file.type, attachment_data: data };
    document.querySelector('#attachmentName').textContent = file.name;
    showError('');
  } catch { showError('Unable to read this file.'); }
});
document.querySelector('#conversationFilter').addEventListener('input', renderConversations);
document.querySelectorAll('[data-chat-view]').forEach((button) => button.addEventListener('click', () => {
  activeChatView = button.dataset.chatView;
  document.querySelectorAll('[data-chat-view]').forEach((item) => item.classList.toggle('active', item === button));
  const requestsView = ['requests', 'blocked'].includes(activeChatView);
  conversationList.hidden = requestsView;
  document.querySelector('#conversationFilter').hidden = requestsView;
  document.querySelector('#requestList').hidden = !requestsView;
  renderConversations();
  renderRequests();
}));
document.querySelector('#meetingButton').addEventListener('click', async () => {
  if (!activeConversation || activeConversation.kind !== 'direct') return;
  const peer = activeConversation.participants.find((person) => person.user_id !== currentUser.id);
  if (!peer) return;
  const button = document.querySelector('#meetingButton'); button.disabled = true;
  const meetingWindow = window.open('about:blank', '_blank');
  try {
    const meeting = await request('/api/meetings', { method: 'POST', body: JSON.stringify({ title: `Meet with ${peer.display_name || peer.name}`, invitee_ids: [peer.user_id] }) });
    const link = `${location.origin}/meetings/detail.html?id=${encodeURIComponent(meeting.id)}`;
    const sent = await request(`/api/chat/conversations/${activeConversation.id}/messages`, { method: 'POST', body: JSON.stringify({ content: `Join me in a MeetMind meeting: ${link}` }) });
    appendMessage(sent); await loadConversations();
    if (meetingWindow) meetingWindow.location.href = link;
  } catch (error) { meetingWindow?.close(); showError(error.message); }
  finally { button.disabled = activeConversation?.kind !== 'direct'; }
});
document.querySelector('#blockButton').addEventListener('click', async () => {
  const peer = activeConversation?.participants.find((person) => person.user_id !== currentUser.id);
  if (!peer) return;
  const blocked = blockedUsers.some((user) => user.id === peer.user_id);
  try {
    await request(`/api/chat/users/${peer.user_id}/block`, { method: blocked ? 'DELETE' : 'POST' });
    await loadConversations();
    if (!blocked) { activeConversation = null; chatShell.classList.remove('has-active'); document.querySelector('[data-chat-view="blocked"]').click(); }
  } catch (error) { showError(error.message); }
});
document.querySelector('#userSearch').addEventListener('input', (event) => {
  clearTimeout(searchTimer);
  const query = event.target.value.trim();
  if (query.length < 2) {
    searchGeneration += 1;
    document.querySelector('#userSearchResults').replaceChildren();
    return;
  }
  searchTimer = window.setTimeout(() => void searchUsers(query), 250);
});
messageInput.addEventListener('input', () => {
  sendTyping(true);
  clearTimeout(typingTimer);
  typingTimer = window.setTimeout(() => sendTyping(false), 1200);
});
messageInput.addEventListener('blur', () => sendTyping(false));
document.querySelector('.mobile-back').addEventListener('click', () => {
  closeSocket();
  activeConversation = null;
  chatShell.classList.remove('has-active');
});
window.addEventListener('beforeunload', closeSocket);
window.setInterval(() => { if (!document.hidden) void loadConversations().catch((error) => showError(error.message)); }, 25000);

async function boot() {
  try {
    currentUser = await request('/api/auth/me');
    await loadConversations();
  } catch (error) {
    showError(error.message);
  }
}

void boot();
