const API_URL = window.MEETMIND_API_URL || (
  window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1'
    ? `${window.location.protocol}//${window.location.hostname}:8000`
    : 'https://lucent-hqi0.onrender.com'
);
const TOKEN_KEY = 'meetmind_access_token';
const token = sessionStorage.getItem(TOKEN_KEY);
const state = {
  providers: [],
  conversations: [],
  messages: [],
  currentConversationId: null,
  sending: false,
  controller: null,
  failedContent: '',
  retryMessageId: null,
  streamMessage: null,
};

if (!token) window.location.replace('../login/index.html');

const messageInput = document.querySelector('#messageInput');
const sendButton = document.querySelector('#sendButton');
const newChatButton = document.querySelector('#newChat');
const errorElement = document.querySelector('#chatError');
const errorText = document.querySelector('#chatErrorText');
const stopButton = document.querySelector('#stopButton');
const retryButton = document.querySelector('#retryButton');
const clearConversationButton = document.querySelector('#clearConversation');

function showError(message) {
  errorText.textContent = message;
  errorElement.classList.remove('hidden');
  retryButton.classList.toggle('hidden', !state.failedContent);
}

function clearError() {
  errorText.textContent = '';
  errorElement.classList.add('hidden');
  retryButton.classList.add('hidden');
}

async function apiRequest(path, options = {}) {
  let response;
  try {
    response = await fetch(`${API_URL}${path}`, {
      ...options,
      headers: {
        Authorization: `Bearer ${token}`,
        ...(options.body ? { 'Content-Type': 'application/json' } : {}),
        ...(options.headers || {}),
      },
    });
  } catch {
    throw new Error(`Could not connect to the AI API at ${API_URL}. Check that the backend is running.`);
  }

  if (response.status === 401) {
    sessionStorage.removeItem(TOKEN_KEY);
    sessionStorage.removeItem('meetmind_user');
    window.location.replace('../login/index.html');
    throw new Error('Your session expired. Sign in again.');
  }

  let data = {};
  if (response.status === 204) return null;
  try {
    data = await response.json();
  } catch {
    if (response.ok) throw new Error('The AI API returned an invalid response.');
  }
  if (!response.ok) {
    throw new Error(typeof data.detail === 'string' ? data.detail : 'The AI request failed. Please try again.');
  }
  return data;
}

function updateControls() {
  const provider = state.providers[0];
  const canSend = Boolean(provider && provider.available && !state.sending);
  messageInput.disabled = !canSend;
  sendButton.disabled = !canSend;
  sendButton.classList.toggle('hidden', state.sending);
  stopButton.classList.toggle('hidden', !state.sending);
  stopButton.disabled = !state.sending;
  clearConversationButton.disabled = !state.currentConversationId || state.sending;
  document.querySelector('#thinkingIndicator').classList.toggle('hidden', !state.sending);
  document.querySelectorAll('.conversation-item').forEach((item) => { item.disabled = state.sending; });
  newChatButton.disabled = !provider || !provider.available || state.sending;
}

function renderProviders(data) {
  state.providers = data.providers || [];
  const status = document.querySelector('#availabilityStatus');
  status.textContent = data.configured ? '' : 'MeetMind AI is temporarily unavailable. Please try again later.';
  status.classList.toggle('hidden', Boolean(data.configured));
  if (!data.configured) showError(status.textContent);
  else clearError();
  updateControls();
}

function renderConversationList() {
  const list = document.querySelector('#conversationList');
  list.replaceChildren();
  if (!state.conversations.length) {
    const empty = document.createElement('p');
    empty.className = 'history-empty';
    empty.textContent = 'Your saved conversations will appear here.';
    list.append(empty);
    return;
  }

  state.conversations.forEach((conversation) => {
    const entry = document.createElement('div');
    entry.className = 'conversation-entry';
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'conversation-item';
    button.classList.toggle('active', conversation.id === state.currentConversationId);
    button.addEventListener('click', () => void openConversation(conversation));

    const title = document.createElement('span');
    title.className = 'conversation-title';
    title.textContent = conversation.title;
    const meta = document.createElement('span');
    meta.className = 'conversation-meta';
    const date = new Date(conversation.updated_at);
    meta.textContent = Number.isNaN(date.getTime()) ? '' : date.toLocaleDateString([], { month: 'short', day: 'numeric' });
    button.append(title, meta);
    const actions = document.createElement('div'); actions.className = 'conversation-actions';
    for (const actionName of ['Rename', 'Delete']) {
      const action = document.createElement('button'); action.type = 'button'; action.textContent = actionName;
      action.addEventListener('click', async (event) => {
        event.stopPropagation();
        if (actionName === 'Rename') {
          const nextTitle = window.prompt('Rename conversation', conversation.title);
          if (!nextTitle?.trim()) return;
          try { await apiRequest(`/api/ai/conversations/${conversation.id}`, { method: 'PATCH', body: JSON.stringify({ title: nextTitle.trim() }) }); await refreshConversations(); }
          catch (error) { showError(error.message); }
        } else if (window.confirm('Delete this conversation and its messages?')) {
          try {
            await apiRequest(`/api/ai/conversations/${conversation.id}`, { method: 'DELETE' });
            if (state.currentConversationId === conversation.id) startNewConversation();
            await refreshConversations();
          } catch (error) { showError(error.message); }
        }
      });
      actions.append(action);
    }
    entry.append(button, actions); list.append(entry);
  });
}

function renderMessages() {
  const container = document.querySelector('#messages');
  container.replaceChildren();
  if (!state.messages.length) {
    const welcome = document.createElement('div');
    welcome.className = 'welcome-state';
    const mark = document.createElement('div');
    mark.className = 'welcome-mark';
    mark.textContent = '✦';
    const heading = document.createElement('h2');
    heading.textContent = 'What would you like to explore?';
    const copy = document.createElement('p');
    copy.textContent = 'Your chats are private to your account and saved so you can continue later.';
    welcome.append(mark, heading, copy);
    container.append(welcome);
    return;
  }

  state.messages.forEach((message) => {
    const article = document.createElement('article');
    article.className = `message ${message.role}`;
    const role = document.createElement('span');
    role.className = 'message-role';
    role.textContent = message.role === 'user' ? 'YOU' : 'MEETMIND AI';
    const content = document.createElement('p');
    content.className = 'message-content';
    content.textContent = message.content;
    const time = document.createElement('time');
    time.className = 'message-time';
    const date = new Date(message.created_at);
    time.dateTime = message.created_at;
    time.textContent = Number.isNaN(date.getTime()) ? '' : date.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
    article.append(role, content, time);
    container.append(article);
  });
  container.scrollTop = container.scrollHeight;
}

async function refreshConversations() {
  state.conversations = await apiRequest('/api/ai/conversations');
  renderConversationList();
}

async function openConversation(conversation) {
  if (state.sending) return;
  clearError();
  state.currentConversationId = conversation.id;
  updateControls();
  renderConversationList();
  try {
    state.messages = await apiRequest(`/api/ai/conversations/${encodeURIComponent(conversation.id)}/messages`);
    renderMessages();
  } catch (error) {
    showError(error.message);
  }
}

function startNewConversation() {
  if (state.sending) return;
  clearError();
  state.currentConversationId = null;
  state.messages = [];
  updateControls();
  renderConversationList();
  renderMessages();
  messageInput.focus();
}

async function ensureConversation() {
  if (state.currentConversationId) return;
  const conversation = await apiRequest('/api/ai/conversations', {
    method: 'POST',
    body: JSON.stringify({}),
  });
  state.currentConversationId = conversation.id;
  state.conversations.unshift(conversation);
  updateControls();
  renderConversationList();
}

async function sendMessage(event) {
  event.preventDefault();
  const content = (state.failedContent || messageInput.value).trim();
  if (!content || state.sending) return;

  clearError();
  state.failedContent = '';
  const clientMessageId = state.retryMessageId || crypto.randomUUID();
  state.retryMessageId = clientMessageId;
  state.sending = true;
  state.controller = new AbortController();
  state.streamMessage = null;
  updateControls();
  const previousConversationId = state.currentConversationId;
  try {
    await ensureConversation();
    const requestBody = {
      content,
      client_message_id: clientMessageId,
    };
    await streamAIMessage(state.currentConversationId, requestBody, state.controller.signal, content);
    state.retryMessageId = null;
    messageInput.value = '';
    state.failedContent = '';
    await refreshConversations();
    renderMessages();
  } catch (error) {
    if (error.name === 'AbortError') {
      state.retryMessageId = null;
      state.failedContent = '';
      await new Promise((resolve) => window.setTimeout(resolve, 180));
      if (state.currentConversationId) {
        try { state.messages = await apiRequest(`/api/ai/conversations/${encodeURIComponent(state.currentConversationId)}/messages`); renderMessages(); await refreshConversations(); } catch { }
      }
    } else {
      state.failedContent = content;
      state.retryMessageId = clientMessageId;
      showError(error.message);
    }
    if (error.name !== 'AbortError' && state.currentConversationId) {
      try {
        state.messages = await apiRequest(
          `/api/ai/conversations/${encodeURIComponent(state.currentConversationId)}/messages`,
        );
        renderMessages();
        await refreshConversations();
      } catch {
        if (previousConversationId === null && !state.currentConversationId) {
          state.messages = [];
          renderMessages();
        }
      }
    }
  } finally {
    state.sending = false;
    state.controller = null;
    state.streamMessage = null;
    updateControls();
  }
}

async function streamAIMessage(conversationId, payload, signal, originalContent) {
  let response;
  try {
    response = await fetch(`${API_URL}/api/ai/conversations/${encodeURIComponent(conversationId)}/messages?stream=true`, {
      method: 'POST',
      headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json', Accept: 'text/event-stream' },
      body: JSON.stringify(payload),
      signal,
    });
  } catch (error) {
    if (signal.aborted) throw error;
    throw new Error('Could not connect to the MeetMind AI API. Check that the backend is running.');
  }
  if (response.status === 401) {
    sessionStorage.removeItem(TOKEN_KEY); sessionStorage.removeItem('meetmind_user');
    window.location.replace('../login/index.html'); throw new Error('Your session expired. Sign in again.');
  }
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(typeof body.detail === 'string' ? body.detail : 'MeetMind AI could not start this response.');
  }
  const reader = response.body?.getReader();
  if (!reader) throw new Error('This browser does not support streamed AI responses.');
  const decoder = new TextDecoder();
  let buffer = '';
  let completed = false;
  const consume = (block) => {
    let eventName = 'message'; let data = '';
    for (const line of block.split('\n')) {
      if (line.startsWith('event:')) eventName = line.slice(6).trim();
      else if (line.startsWith('data:')) data += line.slice(5).trim();
    }
    if (!data) return;
    const payloadData = JSON.parse(data);
    if (eventName === 'user') {
      if (!state.messages.some((item) => item.id === payloadData.id)) state.messages.push(payloadData);
      messageInput.value = '';
      renderMessages();
    } else if (eventName === 'delta') {
      if (!state.streamMessage) {
        state.streamMessage = { id: `stream-${payload.client_message_id}`, role: 'assistant', content: '', created_at: new Date().toISOString() };
        state.messages.push(state.streamMessage);
      }
      state.streamMessage.content += payloadData.text || '';
      document.querySelector('#thinkingIndicator').textContent = 'MeetMind AI is responding…';
      renderMessages();
    } else if (eventName === 'done') {
      completed = true;
      if (state.streamMessage) Object.assign(state.streamMessage, payloadData);
      else state.messages.push(payloadData);
      state.streamMessage = null;
      renderMessages();
    } else if (eventName === 'error') {
      const failure = new Error(payloadData.detail || 'MeetMind AI could not complete this response.');
      failure.status = payloadData.status;
      throw failure;
    }
  };
  try {
    while (true) {
      const { value, done } = await reader.read();
      buffer += decoder.decode(value || new Uint8Array(), { stream: !done }).replace(/\r\n/g, '\n');
      let boundary;
      while ((boundary = buffer.indexOf('\n\n')) >= 0) {
        const block = buffer.slice(0, boundary); buffer = buffer.slice(boundary + 2); consume(block);
      }
      if (done) break;
    }
  } finally {
    if (!completed && signal.aborted) await reader.cancel().catch(() => {});
  }
  if (!completed && signal.aborted) throw new DOMException('Generation stopped.', 'AbortError');
  if (!completed) throw new Error('The AI response ended before completion. Select Retry to continue.');
}

function stopGeneration() {
  state.controller?.abort();
}

async function initialize() {
  try {
    renderProviders(await apiRequest('/api/ai/providers'));
    await refreshConversations();
    if (state.conversations.length) await openConversation(state.conversations[0]);
    else renderMessages();
  } catch (error) {
    showError(error.message);
  }
}

newChatButton.addEventListener('click', startNewConversation);
document.querySelector('#messageForm').addEventListener('submit', sendMessage);
stopButton.addEventListener('click', stopGeneration);
retryButton.addEventListener('click', () => { if (!state.failedContent || state.sending) return; messageInput.value = state.failedContent; document.querySelector('#messageForm').requestSubmit(); });
clearConversationButton.addEventListener('click', async () => {
  if (!state.currentConversationId || state.sending || !window.confirm('Clear all messages from this conversation?')) return;
  try {
    await apiRequest(`/api/ai/conversations/${encodeURIComponent(state.currentConversationId)}/messages`, { method: 'DELETE' });
    state.messages = [];
    const current = state.conversations.find((item) => item.id === state.currentConversationId);
    if (current) current.title = 'New conversation';
    await refreshConversations(); renderMessages(); clearError();
  } catch (error) { showError(error.message); }
});
messageInput.addEventListener('keydown', (event) => {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); document.querySelector('#messageForm').requestSubmit(); }
});
initialize();
