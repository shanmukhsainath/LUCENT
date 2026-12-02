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
const groupSettingsDialog = document.querySelector('#groupSettingsDialog');
const selectedUsers = new Map();
let currentUser;
let conversations = [];
let connections = [];
let connectionRequests = [];
let blockedUsers = [];
let activeChatView = 'chats';
let conversationDialogMode = 'direct';
let activeConversation;
let socket;
let inboxSocket;
let socketGeneration = 0;
let reconnectDelay = 1000;
let reconnectTimer;
let inboxReconnectDelay = 1000;
let inboxReconnectTimer;
let inboxHeartbeatTimer;
let heartbeatTimer;
let typingTimer;
let isTyping = false;
let searchTimer;
let searchGeneration = 0;
let groupSearchGeneration = 0;
let groupSearchTimer;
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
  const visible = conversations.filter((conversation) => {
    const typeMatches = activeChatView === 'groups'
      ? conversation.kind === 'group'
      : activeChatView === 'private'
        ? conversation.kind === 'direct'
        : true;
    return typeMatches && conversationName(conversation).toLowerCase().includes(filter);
  });
  conversationList.replaceChildren();
  if (!visible.length) {
    const empty = document.createElement('p');
    empty.className = 'chat-error';
    empty.textContent = filter ? 'No matching conversations.' : 'No conversations yet. Start a message or create a group.';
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
    const peer = conversation.kind === 'direct'
      ? conversation.participants.find((participant) => participant.user_id !== currentUser?.id)
      : null;
    setAvatar(avatar, peer, conversationName(conversation));
    const copy = document.createElement('span');
    copy.className = 'conversation-copy';
    const title = document.createElement('strong');
    title.textContent = conversationName(conversation);
    const detail = document.createElement('small');
    detail.textContent = conversation.kind === 'group'
      ? `${conversation.participants.length} members`
      : peer?.is_online ? 'Online' : 'Private chat';
    copy.append(title, detail);
    if (conversation.last_message_preview) {
      const preview = document.createElement('small');
      preview.className = 'conversation-preview';
      preview.textContent = conversation.last_message_preview;
      copy.append(preview);
    }
    button.append(avatar, copy);
    if (conversation.unread_count) {
      const unread = document.createElement('span');
      unread.className = 'conversation-unread';
      unread.textContent = conversation.unread_count > 99 ? '99+' : String(conversation.unread_count);
      button.append(unread);
    }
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
  [...messages]
    .sort((left, right) => new Date(left.created_at) - new Date(right.created_at) || left.id.localeCompare(right.id))
    .forEach(appendMessage);
  messageList.scrollTop = messageList.scrollHeight;
}

function appendMessage(message) {
  if (messageList.querySelector(`[data-message-id="${CSS.escape(message.id)}"]`)) return;
  const shouldScroll = messageList.scrollHeight - messageList.scrollTop - messageList.clientHeight < 48;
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
  const next = [...messageList.querySelectorAll('.message[data-message-id]')].find((item) => {
    const existingTime = new Date(item.querySelector('time')?.dateTime || 0).getTime();
    const messageTimeValue = new Date(message.created_at).getTime();
    return existingTime > messageTimeValue
      || (existingTime === messageTimeValue && item.dataset.messageId.localeCompare(message.id) > 0);
  });
  messageList.insertBefore(article, next || null);
  if (shouldScroll) messageList.scrollTop = messageList.scrollHeight;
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
    void request(`/api/chat/conversations/${encodeURIComponent(activeConversation.id)}/messages`)
      .then((messages) => {
        if (generation === socketGeneration && activeConversation) renderMessages(messages);
      })
      .catch((error) => showError(error.message));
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
  connection.onclose = (event) => {
    if (generation !== socketGeneration || connection !== socket || !activeConversation) return;
    clearInterval(heartbeatTimer);
    socket = null;
    isTyping = false;
    if (event.code === 4401 || event.code === 4403) {
      setConnectionStatus('offline', 'Access ended');
      return;
    }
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
    ? conversation.description || `${members.length} members`
    : 'Private conversation';
  const peer = conversation.participants.find((participant) => participant.user_id !== currentUser.id);
  readAtByUser.clear();
  if (peer?.last_read_at) readAtByUser.set(peer.user_id, peer.last_read_at);
  setAvatar(document.querySelector('#conversationAvatar'), conversation.kind === 'direct' ? peer : null, conversationName(conversation));
  if (conversation.kind === 'direct') document.querySelector('#conversationSubtitle').textContent = peer?.is_online ? 'Online' : 'Offline';
  document.querySelector('#meetingButton').disabled = conversation.kind !== 'direct';
  const blockButton = document.querySelector('#blockButton');
  blockButton.hidden = conversation.kind !== 'direct';
  blockButton.textContent = blockedUsers.some((user) => user.id === peer?.user_id) ? 'Unblock' : 'Block';
  document.querySelector('#groupSettingsButton').hidden = conversation.kind !== 'group';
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

function updateConversation(conversation) {
  const index = conversations.findIndex((item) => item.id === conversation.id);
  const previous = index >= 0 ? conversations[index] : null;
  const updated = {
    ...previous,
    ...conversation,
    unread_count: previous?.unread_count ?? conversation.unread_count ?? 0,
    last_message_preview: conversation.last_message_preview || previous?.last_message_preview || null,
    last_message_at: conversation.last_message_at || previous?.last_message_at || null,
  };
  if (index >= 0) conversations[index] = updated;
  else conversations.unshift(updated);
  conversations.sort((left, right) => new Date(right.updated_at) - new Date(left.updated_at));
  if (activeConversation?.id === updated.id) {
    activeConversation = updated;
    document.querySelector('#conversationTitle').textContent = conversationName(updated);
    const peer = updated.kind === 'direct'
      ? updated.participants.find((item) => item.user_id !== currentUser.id)
      : null;
    setAvatar(document.querySelector('#conversationAvatar'), peer, conversationName(updated));
    document.querySelector('#conversationSubtitle').textContent = updated.kind === 'group'
      ? updated.description || `${updated.participants.length} members`
      : peer?.is_online ? 'Online' : 'Offline';
    if (groupSettingsDialog.open) renderGroupMembers();
  }
  renderConversations();
}

function removeConversation(conversationId) {
  conversations = conversations.filter((conversation) => conversation.id !== conversationId);
  if (activeConversation?.id === conversationId) {
    closeSocket();
    activeConversation = null;
    chatShell.classList.remove('has-active');
    document.querySelector('#conversationTitle').textContent = 'Your conversations';
    document.querySelector('#conversationSubtitle').textContent = 'Choose a conversation or start a new one.';
    document.querySelector('#groupSettingsButton').hidden = true;
    messageInput.disabled = true;
    sendButton.disabled = true;
    renderMessages([]);
  }
  renderConversations();
}

function handleInboxEvent(message) {
  const payload = message.payload || {};
  if (message.type === 'CONVERSATION_UPSERTED' && payload.id) {
    updateConversation(payload);
    return;
  }
  if (message.type === 'CONVERSATION_REMOVED' && payload.conversation_id) {
    removeConversation(payload.conversation_id);
    return;
  }
  if (message.type === 'MESSAGE_CREATED' && payload.conversation_id) {
    const conversation = conversations.find((item) => item.id === payload.conversation_id);
    if (!conversation) {
      void loadConversations().then(() => handleInboxEvent(message)).catch((error) => showError(error.message));
      return;
    }
    conversation.last_message_preview = payload.content || (
      payload.attachment_name ? `Attachment: ${payload.attachment_name}` : 'Attachment'
    );
    conversation.last_message_at = payload.created_at;
    conversation.updated_at = payload.created_at;
    if (activeConversation?.id === conversation.id) {
      appendMessage(payload);
      if (payload.sender_id !== currentUser.id) void markConversationRead(conversation.id);
    } else if (payload.sender_id !== currentUser.id) {
      conversation.unread_count = (conversation.unread_count || 0) + 1;
    }
    conversations.sort((left, right) => new Date(right.updated_at) - new Date(left.updated_at));
    renderConversations();
    return;
  }
  if (message.type === 'MESSAGE_UPDATED') {
    if (activeConversation?.id === payload.conversation_id) updateMessage(payload);
    const conversation = conversations.find((item) => item.id === payload.conversation_id);
    if (conversation && new Date(payload.created_at) >= new Date(conversation.last_message_at || 0)) {
      conversation.last_message_preview = payload.content;
      renderConversations();
    }
    return;
  }
  if (message.type === 'MESSAGE_DELETED') {
    if (activeConversation?.id === payload.conversation_id) deleteMessageLocally(payload.id);
    const conversation = conversations.find((item) => item.id === payload.conversation_id);
    if (conversation) {
      conversation.last_message_preview = 'Message deleted.';
      renderConversations();
      void loadConversations().catch((error) => showError(error.message));
    }
    return;
  }
  if (message.type === 'READ_RECEIPT') updateReadIndicators(payload.user_id, payload.read_at);
}

function closeInboxSocket() {
  clearTimeout(inboxReconnectTimer);
  clearInterval(inboxHeartbeatTimer);
  inboxReconnectTimer = null;
  inboxHeartbeatTimer = null;
  if (inboxSocket) {
    inboxSocket.onclose = null;
    inboxSocket.close();
  }
  inboxSocket = null;
}

function connectInboxSocket() {
  if (!token || inboxSocket) return;
  clearTimeout(inboxReconnectTimer);
  const api = new URL(API_URL, window.location.href);
  api.protocol = api.protocol === 'https:' ? 'wss:' : 'ws:';
  const connection = new WebSocket(`${api.origin}/ws/messages`, ['meetmind-chat', `bearer.${token}`]);
  inboxSocket = connection;
  connection.onopen = () => {
    if (connection !== inboxSocket) return;
    inboxReconnectDelay = 1000;
    inboxHeartbeatTimer = window.setInterval(() => {
      if (connection.readyState === WebSocket.OPEN) connection.send(JSON.stringify({ type: 'PING' }));
    }, 20000);
    void loadConversations().catch((error) => showError(error.message));
    if (activeConversation) {
      void request(`/api/chat/conversations/${encodeURIComponent(activeConversation.id)}/messages`)
        .then((messages) => {
          if (activeConversation) renderMessages(messages);
        })
        .catch((error) => showError(error.message));
    }
  };
  connection.onmessage = (event) => {
    if (connection !== inboxSocket) return;
    try {
      const message = JSON.parse(event.data);
      if (message.type !== 'PONG') handleInboxEvent(message);
    } catch (error) {
      showError(`Unable to process inbox update: ${error.message}`);
    }
  };
  connection.onclose = (event) => {
    if (connection !== inboxSocket) return;
    clearInterval(inboxHeartbeatTimer);
    inboxHeartbeatTimer = null;
    inboxSocket = null;
    if (event.code === 4401 || event.code === 4403) return;
    inboxReconnectTimer = window.setTimeout(connectInboxSocket, inboxReconnectDelay);
    inboxReconnectDelay = Math.min(inboxReconnectDelay * 2, 15000);
  };
  connection.onerror = () => showError('Inbox connection interrupted. Reconnecting…');
}

function groupIsAdmin(conversation = activeConversation) {
  return Boolean(conversation?.participants.some(
    (participant) => participant.user_id === currentUser?.id && participant.role === 'admin',
  ));
}

function setGroupSettingsStatus(message, success = false) {
  const status = document.querySelector('#groupSettingsError');
  status.textContent = message;
  status.classList.toggle('success', success);
}

function renderGroupMembers() {
  if (!activeConversation || activeConversation.kind !== 'group') return;
  const admin = groupIsAdmin();
  document.querySelector('#groupAdminFields').hidden = !admin;
  document.querySelector('#manageGroupTitle').value = activeConversation.title || '';
  document.querySelector('#manageGroupDescription').value = activeConversation.description || '';
  const list = document.querySelector('#groupMemberList');
  list.replaceChildren();
  for (const member of activeConversation.participants) {
    const row = document.createElement('div');
    row.className = 'group-member';
    const avatar = document.createElement('span');
    avatar.className = 'conversation-avatar';
    setAvatar(avatar, member, member.display_name || member.name);
    const copy = document.createElement('span');
    copy.className = 'group-member-copy';
    const name = document.createElement('strong');
    name.textContent = member.user_id === currentUser.id ? `${member.display_name || member.name} (you)` : member.display_name || member.name;
    const role = document.createElement('small');
    role.textContent = `${member.role === 'admin' ? 'Admin' : 'Member'}${member.is_online ? ' · Online' : ''}`;
    copy.append(name, role);
    row.append(avatar, copy);
    if (admin && member.user_id !== currentUser.id) {
      const roleButton = document.createElement('button');
      roleButton.type = 'button';
      roleButton.textContent = member.role === 'admin' ? 'Remove admin' : 'Make admin';
      roleButton.addEventListener('click', () => void setGroupMemberRole(member.user_id, member.role === 'admin' ? 'member' : 'admin'));
      const removeButton = document.createElement('button');
      removeButton.type = 'button';
      removeButton.className = 'danger';
      removeButton.textContent = 'Remove';
      removeButton.addEventListener('click', () => void removeGroupMember(member.user_id));
      row.append(roleButton, removeButton);
    }
    list.append(row);
  }
}

async function openGroupSettings() {
  if (!activeConversation || activeConversation.kind !== 'group') return;
  clearTimeout(groupSearchTimer);
  groupSearchGeneration += 1;
  document.querySelector('#groupMemberSearch').value = '';
  document.querySelector('#groupMemberSearchResults').replaceChildren();
  renderGroupMembers();
  setGroupSettingsStatus('');
  groupSettingsDialog.showModal();
}

async function saveGroupDetails() {
  if (!activeConversation || !groupIsAdmin()) return;
  try {
    const updated = await request(`/api/chat/conversations/${encodeURIComponent(activeConversation.id)}`, {
      method: 'PATCH',
      body: JSON.stringify({
        title: document.querySelector('#manageGroupTitle').value.trim(),
        description: document.querySelector('#manageGroupDescription').value.trim() || null,
      }),
    });
    updateConversation(updated);
    setGroupSettingsStatus('Group details saved.', true);
  } catch (error) {
    setGroupSettingsStatus(error.message);
  }
}

async function searchGroupMembers(query, generation) {
  const results = document.querySelector('#groupMemberSearchResults');
  try {
    const users = await request(`/api/chat/users?query=${encodeURIComponent(query)}`);
    if (generation !== groupSearchGeneration) return;
    results.replaceChildren();
    const existing = new Set(activeConversation?.participants.map((member) => member.user_id) || []);
    const available = users.filter((user) => !existing.has(user.id));
    if (!available.length) {
      const empty = document.createElement('p');
      empty.className = 'chat-error';
      empty.textContent = 'No new matching users found.';
      results.append(empty);
      return;
    }
    for (const user of available) {
      const row = document.createElement('div'); row.className = 'user-result';
      const title = document.createElement('span');
      title.innerHTML = `<strong>${escapeHtml(user.display_name || user.name)}</strong><small>${escapeHtml(user.email)} · ${user.is_online ? 'Online' : 'Offline'}</small>`;
      const add = document.createElement('button'); add.type = 'button'; add.textContent = 'Add';
      add.addEventListener('click', async () => {
        add.disabled = true;
        try {
          const updated = await request(`/api/chat/conversations/${encodeURIComponent(activeConversation.id)}/members`, {
            method: 'POST',
            body: JSON.stringify({ user_ids: [user.id] }),
          });
          updateConversation(updated);
          await loadConversations();
          document.querySelector('#groupMemberSearch').value = '';
          results.replaceChildren();
        } catch (error) {
          add.disabled = false;
          setGroupSettingsStatus(error.message);
        }
      });
      row.append(title, add);
      results.append(row);
    }
  } catch (error) {
    if (generation === groupSearchGeneration) setGroupSettingsStatus(error.message);
  }
}

async function setGroupMemberRole(userId, role) {
  if (!activeConversation) return;
  try {
    const updated = await request(`/api/chat/conversations/${encodeURIComponent(activeConversation.id)}/members/${encodeURIComponent(userId)}`, {
      method: 'PATCH',
      body: JSON.stringify({ role }),
    });
    updateConversation(updated);
  } catch (error) {
    setGroupSettingsStatus(error.message);
  }
}

async function removeGroupMember(userId) {
  if (!activeConversation) return;
  try {
    const updated = await request(`/api/chat/conversations/${encodeURIComponent(activeConversation.id)}/members/${encodeURIComponent(userId)}`, {
      method: 'DELETE',
    });
    updateConversation(updated);
  } catch (error) {
    setGroupSettingsStatus(error.message);
  }
}

async function leaveGroup() {
  if (!activeConversation || !window.confirm('Leave this group? You will no longer receive new messages.')) return;
  try {
    const conversationId = activeConversation.id;
    await request(`/api/chat/conversations/${encodeURIComponent(conversationId)}/leave`, { method: 'POST' });
    groupSettingsDialog.close();
    removeConversation(conversationId);
  } catch (error) {
    setGroupSettingsStatus(error.message);
  }
}

function renderUserResults(users) {
  const results = document.querySelector('#userSearchResults');
  results.replaceChildren();
  if (!users.length) {
    const empty = document.createElement('p');
    empty.className = 'chat-error';
    empty.textContent = 'No matching users found.';
    results.append(empty);
    return;
  }
  for (const user of users) {
    if (selectedUsers.has(user.id)) continue;
    const row = document.createElement('div'); row.className = 'user-result';
    const avatar = document.createElement('span'); avatar.className = 'conversation-avatar';
    setAvatar(avatar, user, user.display_name || user.name);
    const title = document.createElement('span');
    title.innerHTML = `<strong>${escapeHtml(user.display_name || user.name)}</strong><small>${escapeHtml(user.email)} · ${user.is_online ? 'Online' : 'Offline'}</small>`;
    const action = document.createElement('button'); action.type = 'button';
    action.textContent = 'Select';
    action.addEventListener('click', () => {
      if (conversationDialogMode === 'direct') selectedUsers.clear();
      selectedUsers.set(user.id, user);
      renderSelectedUsers();
      renderUserResults(users);
    });
    row.append(avatar, title, action); results.append(row);
  }
}

function openConversationDialog(mode) {
  clearTimeout(searchTimer);
  searchGeneration += 1;
  conversationDialogMode = mode;
  selectedUsers.clear();
  document.querySelector('#newConversationTitle').textContent = mode === 'group' ? 'Create a group' : 'Start a private message';
  document.querySelector('#groupFields').hidden = mode !== 'group';
  document.querySelector('#groupTitle').value = '';
  document.querySelector('#groupDescription').value = '';
  document.querySelector('#userSearch').value = '';
  document.querySelector('#userSearchResults').replaceChildren();
  document.querySelector('#dialogError').textContent = '';
  renderSelectedUsers();
  dialog.showModal();
  document.querySelector('#userSearch').focus();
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
      if (query.length >= 3) void searchUsers(query, ++searchGeneration);
    });
    container.append(chip);
  }
  const createButton = document.querySelector('#createConversationButton');
  const isGroup = conversationDialogMode === 'group';
  createButton.disabled = isGroup
    ? selectedUsers.size < 2 || !document.querySelector('#groupTitle').value.trim()
    : selectedUsers.size !== 1;
  createButton.textContent = isGroup ? 'Create group' : 'Open conversation';
}

async function searchUsers(query, generation) {
  try {
    const users = await request(`/api/chat/users?query=${encodeURIComponent(query)}`);
    if (generation === searchGeneration) renderUserResults(users);
  } catch (error) {
    if (generation === searchGeneration) document.querySelector('#dialogError').textContent = error.message;
  }
}

async function createConversation() {
  const isGroup = conversationDialogMode === 'group';
  const title = document.querySelector('#groupTitle').value.trim();
  if (isGroup && (!title || selectedUsers.size < 2)) {
    document.querySelector('#dialogError').textContent = 'Add a name and at least two people to create a group.';
    return;
  }
  const button = document.querySelector('#createConversationButton');
  button.disabled = true;
  document.querySelector('#dialogError').textContent = '';
  try {
    const conversation = await request('/api/chat/conversations', {
      method: 'POST',
      body: JSON.stringify({
        participant_ids: [...selectedUsers.keys()],
        title: isGroup ? title : null,
        description: isGroup ? document.querySelector('#groupDescription').value.trim() || null : null,
      }),
    });
    dialog.close();
    selectedUsers.clear();
    document.querySelector('#userSearch').value = '';
    document.querySelector('#groupTitle').value = '';
    document.querySelector('#groupDescription').value = '';
    document.querySelector('#userSearchResults').replaceChildren();
    renderSelectedUsers();
    await loadConversations();
    const saved = conversations.find((item) => item.id === conversation.id) || conversation;
    await openConversation(saved);
  } catch (error) {
    document.querySelector('#dialogError').textContent = error.message;
  } finally {
    renderSelectedUsers();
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

document.querySelector('#newConversationButton').addEventListener('click', () => openConversationDialog('direct'));
document.querySelector('#createGroupButton').addEventListener('click', () => openConversationDialog('group'));
document.querySelector('#createConversationButton').addEventListener('click', () => void createConversation());
document.querySelector('#groupTitle').addEventListener('input', renderSelectedUsers);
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
document.querySelector('#groupSettingsButton').addEventListener('click', () => void openGroupSettings());
document.querySelector('#saveGroupDetails').addEventListener('click', () => void saveGroupDetails());
document.querySelector('#leaveGroupButton').addEventListener('click', () => void leaveGroup());
document.querySelector('#groupMemberSearch').addEventListener('input', (event) => {
  clearTimeout(groupSearchTimer);
  const generation = ++groupSearchGeneration;
  const query = event.target.value.trim();
  if (query.length < 3) {
    document.querySelector('#groupMemberSearchResults').replaceChildren();
    return;
  }
  groupSearchTimer = window.setTimeout(() => void searchGroupMembers(query, generation), 300);
});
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
  const generation = ++searchGeneration;
  const query = event.target.value.trim();
  if (query.length < 3) {
    const results = document.querySelector('#userSearchResults');
    results.replaceChildren();
    if (query.length > 0) {
      const hint = document.createElement('p');
      hint.className = 'chat-error';
      hint.textContent = 'Enter at least 3 characters to search.';
      results.append(hint);
    }
    return;
  }
  searchTimer = window.setTimeout(() => void searchUsers(query, generation), 300);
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
window.addEventListener('beforeunload', () => {
  closeSocket();
  closeInboxSocket();
});
window.setInterval(() => { if (!document.hidden) void loadConversations().catch((error) => showError(error.message)); }, 25000);

async function boot() {
  try {
    currentUser = await request('/api/auth/me');
    await loadConversations();
    connectInboxSocket();
  } catch (error) {
    showError(error.message);
  }
}

void boot();
