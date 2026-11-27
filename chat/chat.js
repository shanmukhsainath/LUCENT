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
  const visible = conversations.filter((conversation) => conversationName(conversation).toLowerCase().includes(filter));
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
    avatar.textContent = initials(conversationName(conversation));
    const copy = document.createElement('span');
    copy.className = 'conversation-copy';
    const title = document.createElement('strong');
    title.textContent = conversationName(conversation);
    const detail = document.createElement('small');
    detail.textContent = conversation.kind === 'group'
      ? `${conversation.participants.length} members`
      : 'Private conversation';
    copy.append(title, detail);
    button.append(avatar, copy);
    button.addEventListener('click', () => void openConversation(conversation));
    conversationList.append(button);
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
  content.textContent = message.content;
  meta.append(sender, time);
  article.append(meta, content);
  messageList.append(article);
  messageList.scrollTop = messageList.scrollHeight;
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
  socketUrl.searchParams.set('token', token);
  const connection = new WebSocket(socketUrl);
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

async function markConversationRead(conversationId) {
  try {
    await request(`/api/chat/conversations/${encodeURIComponent(conversationId)}/read`, { method: 'POST' });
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
  document.querySelector('#conversationAvatar').textContent = initials(conversationName(conversation));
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
  conversations = await request('/api/chat/conversations');
  renderConversations();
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
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'user-result';
    button.innerHTML = `<span class="conversation-avatar">${escapeHtml(initials(user.display_name || user.name))}</span><span><strong>${escapeHtml(user.display_name || user.name)}</strong><small>${escapeHtml(user.name)}</small></span>`;
    button.addEventListener('click', () => {
      selectedUsers.set(user.id, user);
      renderSelectedUsers();
      renderUserResults(users);
    });
    results.append(button);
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
  if (!content) return;
  isSending = true;
  sendButton.disabled = true;
  showError('');
  try {
    const message = await request(`/api/chat/conversations/${encodeURIComponent(activeConversation.id)}/messages`, {
      method: 'POST',
      body: JSON.stringify({ content }),
    });
    appendMessage(message);
    messageInput.value = '';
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
document.querySelector('#conversationFilter').addEventListener('input', renderConversations);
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

async function boot() {
  try {
    currentUser = await request('/api/auth/me');
    await loadConversations();
  } catch (error) {
    showError(error.message);
  }
}

void boot();
