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
};

if (!token) window.location.replace('../login/index.html');

const providerSelect = document.querySelector('#providerSelect');
const modelInput = document.querySelector('#modelInput');
const messageInput = document.querySelector('#messageInput');
const sendButton = document.querySelector('#sendButton');
const newChatButton = document.querySelector('#newChat');
const errorElement = document.querySelector('#chatError');

function showError(message) {
  errorElement.textContent = message;
  errorElement.classList.remove('hidden');
}

function clearError() {
  errorElement.textContent = '';
  errorElement.classList.add('hidden');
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
  const provider = state.providers.find((item) => item.id === providerSelect.value);
  const canSend = Boolean(provider && provider.available && !state.sending);
  const newConversation = state.currentConversationId === null;
  providerSelect.disabled = !newConversation || state.providers.length === 0;
  modelInput.disabled = !newConversation || !canSend;
  messageInput.disabled = !canSend;
  sendButton.disabled = !canSend;
  newChatButton.disabled = !provider || !provider.available || state.sending;
}

function renderProviders(data) {
  state.providers = data.providers || [];
  providerSelect.replaceChildren();
  state.providers.forEach((provider) => {
    const option = document.createElement('option');
    option.value = provider.id;
    option.textContent = provider.name;
    providerSelect.append(option);
  });

  const selectedProvider = state.providers[0];
  modelInput.value = selectedProvider?.model || '';
  const status = document.querySelector('#providerStatus');
  if (!data.configured) {
    status.textContent = data.message || 'An AI provider must be configured by the server administrator.';
    status.classList.add('warning');
  } else {
    status.textContent = 'Provider credentials stay on the API server.';
    status.classList.remove('warning');
  }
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
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'conversation-item';
    button.classList.toggle('active', conversation.id === state.currentConversationId);
    button.addEventListener('click', () => openConversation(conversation));

    const title = document.createElement('span');
    title.className = 'conversation-title';
    title.textContent = conversation.title;
    const meta = document.createElement('span');
    meta.className = 'conversation-meta';
    meta.textContent = `${conversation.provider} · ${conversation.model}`;
    button.append(title, meta);
    list.append(button);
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
    role.textContent = message.role === 'user' ? 'YOU' : 'LUCENT AI';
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
  clearError();
  state.currentConversationId = conversation.id;
  providerSelect.value = conversation.provider;
  modelInput.value = conversation.model;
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
  clearError();
  state.currentConversationId = null;
  state.messages = [];
  const provider = state.providers[0];
  if (provider) {
    providerSelect.value = provider.id;
    modelInput.value = provider.model;
  }
  updateControls();
  renderConversationList();
  renderMessages();
  messageInput.focus();
}

async function ensureConversation() {
  if (state.currentConversationId) return;
  const conversation = await apiRequest('/api/ai/conversations', {
    method: 'POST',
    body: JSON.stringify({
      provider: providerSelect.value,
      model: modelInput.value.trim(),
    }),
  });
  state.currentConversationId = conversation.id;
  state.conversations.unshift(conversation);
  updateControls();
  renderConversationList();
}

async function sendMessage(event) {
  event.preventDefault();
  const content = messageInput.value.trim();
  if (!content || state.sending) return;

  clearError();
  state.sending = true;
  updateControls();
  const previousConversationId = state.currentConversationId;
  try {
    await ensureConversation();
    const turn = await apiRequest(
      `/api/ai/conversations/${encodeURIComponent(state.currentConversationId)}/messages`,
      { method: 'POST', body: JSON.stringify({ content }) },
    );
    state.messages.push(turn.user_message, turn.assistant_message);
    messageInput.value = '';
    await refreshConversations();
    renderMessages();
  } catch (error) {
    showError(error.message);
    if (state.currentConversationId) {
      try {
        state.messages = await apiRequest(
          `/api/ai/conversations/${encodeURIComponent(state.currentConversationId)}/messages`,
        );
        if (state.messages.some((message) => message.role === 'user' && message.content === content)) {
          messageInput.value = '';
        }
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
    updateControls();
  }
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
initialize();
