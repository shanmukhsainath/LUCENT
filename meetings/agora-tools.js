(() => {
	'use strict';

	const state = {
		apiUrl: '',
		token: '',
		meetingId: '',
		userName: 'Meeting participant',
		aiRunning: false,
		whiteboard: null,
		whiteboardPromise: null,
		whiteboardResizeObserver: null,
		whiteboardCanManage: false,
		currentTool: 'pencil',
		onAiState: () => {},
	};

	function configure({ apiUrl, token, meetingId, userName, onAiState }) {
		state.apiUrl = apiUrl;
		state.token = token;
		state.meetingId = meetingId;
		state.userName = userName || 'Meeting participant';
		state.onAiState = onAiState || (() => {});
	}

	async function request(path, method = 'GET') {
		const response = await fetch(`${state.apiUrl}${path}`, {
			method,
			headers: { Authorization: `Bearer ${state.token}` },
		});
		const data = await response.json().catch(() => ({}));
		if (!response.ok) throw new Error(data.detail || 'Agora service request failed.');
		return data;
	}

	function setAiState(running) {
		state.aiRunning = Boolean(running);
		state.onAiState(state.aiRunning);
	}

	async function refreshAiState() {
		const result = await request(`/api/meetings/${encodeURIComponent(state.meetingId)}/agora/ai-agent`);
		setAiState(result.running);
	}

	async function toggleAiAgent() {
		const result = await request(
			`/api/meetings/${encodeURIComponent(state.meetingId)}/agora/ai-agent`,
			state.aiRunning ? 'DELETE' : 'POST',
		);
		setAiState(result.status !== 'STOPPED');
		return state.aiRunning;
	}

	function setWhiteboardStatus(message, stateName = 'connected', isError = false) {
		const status = document.querySelector('#whiteboardStatus');
		const label = document.querySelector('#whiteboardStatusText');
		const retry = document.querySelector('[data-whiteboard-retry]');
		if (label) label.textContent = message;
		if (status) status.dataset.state = isError ? 'error' : stateName;
		if (retry) retry.hidden = !isError;
	}

	function escapeHtml(value = '') {
		return String(value).replace(/[&<>"']/g, (character) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[character]));
	}

	function renderCollaborators(members) {
		const container = document.querySelector('#whiteboardCollaborators');
		if (!container || !Array.isArray(members)) return;
		const visible = members.slice(0, 4);
		const names = visible.map((member) => member.payload?.name || 'Meeting participant');
		const extra = Math.max(0, members.length - visible.length);
		container.innerHTML = `<span class="whiteboard-online-count">${members.length} online</span><div class="whiteboard-avatar-stack">${names.map((name) => `<span class="whiteboard-avatar" title="${escapeHtml(name)}">${escapeHtml(name.split(/\s+/).filter(Boolean).slice(0, 2).map((part) => part[0]).join('').toUpperCase() || 'MM')}</span>`).join('')}${extra ? `<span class="whiteboard-avatar whiteboard-avatar-more">+${extra}</span>` : ''}</div>`;
	}

	async function waitForWhiteboardCanvas() {
		const canvas = document.querySelector('#whiteboardCanvas');
		if (!canvas) throw new Error('Whiteboard container is missing from the meeting view.');
		for (let attempt = 0; attempt < 20; attempt += 1) {
			await new Promise((resolve) => window.requestAnimationFrame(resolve));
			const bounds = canvas.getBoundingClientRect();
			if (bounds.width > 0 && bounds.height > 0) return canvas;
			await new Promise((resolve) => window.setTimeout(resolve, 40));
		}
		throw new Error('Whiteboard container has no visible size. Close and reopen the board, then try again.');
	}

	async function joinWhiteboard() {
		if (state.whiteboard) return state.whiteboard;
		if (state.whiteboardPromise) return state.whiteboardPromise;
		state.whiteboardPromise = (async () => {
			setWhiteboardStatus('Connecting to Agora Whiteboard…', 'connecting');
			const credentials = await request(`/api/meetings/${encodeURIComponent(state.meetingId)}/whiteboard/token`);
			if (!window.WhiteWebSdk) throw new Error('Agora Whiteboard SDK did not load. Check your connection and retry.');
			const canvas = await waitForWhiteboardCanvas();
			const sdk = new window.WhiteWebSdk({ appIdentifier: credentials.app_identifier, region: credentials.region });
			const room = await sdk.joinRoom({
				uuid: credentials.room_uuid,
				uid: credentials.uid,
				roomToken: credentials.room_token,
				userPayload: { name: state.userName },
				floatBar: false,
			}, {
				onPhaseChanged(phase) {
					if (phase === 'connected') setWhiteboardStatus('Connected · live changes are syncing.', 'connected');
					else if (phase === 'reconnecting') setWhiteboardStatus('Connection interrupted · Agora is reconnecting…', 'reconnecting');
					else if (phase === 'connecting') setWhiteboardStatus('Connecting to Agora Whiteboard…', 'connecting');
					else if (phase === 'disconnected') setWhiteboardStatus('Connection lost · reconnect to continue.', 'error', true);
				},
				onDisconnectWithError(error) { setWhiteboardStatus(error?.message || 'Connection lost · reconnect to continue.', 'error', true); },
				onKickedWithReason() { setWhiteboardStatus('Your whiteboard access ended. Rejoin the meeting to reconnect.', 'error', true); },
				onRoomStateChanged(change) { if (change.roomMembers) renderCollaborators(change.roomMembers); },
			});
			state.whiteboard = room;
			state.whiteboardCanManage = Boolean(credentials.can_manage);
			room.bindHtmlElement(canvas);
			room.refreshViewSize();
			if (window.ResizeObserver) {
				state.whiteboardResizeObserver?.disconnect();
				state.whiteboardResizeObserver = new ResizeObserver((entries) => {
					const bounds = entries[0]?.contentRect;
					if (bounds?.width > 0 && bounds?.height > 0 && state.whiteboard === room) room.refreshViewSize();
				});
				state.whiteboardResizeObserver.observe(canvas);
			}
			if (room.isWritable) {
				state.currentTool = 'pencil';
				room.setMemberState({ currentApplianceName: 'pencil', strokeColor: [13, 143, 131], strokeWidth: 1, textSize: 24 });
				document.querySelectorAll('[data-whiteboard-tool]').forEach((button) => {
					button.classList.toggle('selected', button.dataset.whiteboardTool === 'pencil');
					button.setAttribute('aria-pressed', String(button.dataset.whiteboardTool === 'pencil'));
				});
			}
			document.querySelectorAll('[data-whiteboard-edit]').forEach((control) => {
				control.disabled = !room.isWritable || (control.hasAttribute('data-whiteboard-host-action') && !state.whiteboardCanManage);
			});
			renderCollaborators(room.state?.roomMembers || []);
			setWhiteboardStatus(room.isWritable ? 'Connected · live changes are syncing.' : 'Connected · view only.', 'connected');
			return room;
		})();
		try { return await state.whiteboardPromise; }
		catch (error) {
			state.whiteboard = null;
			state.whiteboardPromise = null;
			setWhiteboardStatus(error.message || 'Agora Whiteboard could not connect. Try again.', 'error', true);
			throw error;
		}
	}

	async function disconnectWhiteboard() {
		const room = state.whiteboard;
		state.whiteboard = null;
		state.whiteboardPromise = null;
		state.whiteboardResizeObserver?.disconnect();
		state.whiteboardResizeObserver = null;
		if (room) await room.disconnect();
	}

	function setWhiteboardCanManage(canManage) {
		state.whiteboardCanManage = Boolean(canManage);
		document.querySelectorAll('[data-whiteboard-host-action]').forEach((control) => {
			control.disabled = !state.whiteboardCanManage || !state.whiteboard?.isWritable;
		});
	}

	function currentMemberState() {
		const color = document.querySelector('#whiteboardColor')?.value || '#0d8f83';
		const strokeWidth = Number(document.querySelector('#whiteboardWidth')?.value) || 1;
		const rgb = color.match(/[a-f\d]{2}/gi)?.map((part) => parseInt(part, 16)) || [13, 143, 131];
		return { strokeColor: rgb, strokeWidth, textSize: 24 };
	}

	async function applyTool(tool) {
		const room = await joinWhiteboard();
		if (!room.isWritable) throw new Error('This whiteboard is read-only for your role.');
		room.setMemberState({ ...currentMemberState(), currentApplianceName: tool });
		state.currentTool = tool;
	document.querySelectorAll('[data-whiteboard-tool]').forEach((button) => {
		const selected = button.dataset.whiteboardTool === tool;
		button.classList.toggle('selected', selected);
		button.setAttribute('aria-pressed', String(selected));
	});
	}

	function downloadBlob(blob, filename) {
		const url = URL.createObjectURL(blob);
		const link = document.createElement('a');
		link.href = url;
		link.download = filename;
		link.click();
		window.setTimeout(() => URL.revokeObjectURL(url), 1000);
	}

	async function handleWhiteboardAction(action) {
		const room = await joinWhiteboard();
		if (!room.isWritable && !['export', 'zoom-in', 'zoom-out', 'fit'].includes(action)) throw new Error('This whiteboard is read-only for your role.');
		if (action === 'undo') room.undo();
		if (action === 'redo') room.redo();
		if (action === 'zoom-in' || action === 'zoom-out' || action === 'fit') {
			const current = Number(room.state?.cameraState?.scale) || 1;
			const scale = action === 'fit' ? 1 : Math.max(0.25, Math.min(4, current * (action === 'zoom-in' ? 1.2 : 1 / 1.2)));
			room.moveCamera({ scale, animationMode: 'continuous' });
			const zoomValue = document.querySelector('#whiteboardZoomValue');
			if (zoomValue) zoomValue.textContent = `${Math.round(scale * 100)}%`;
		}
		if (action === 'clear') {
			if (!state.whiteboardCanManage) throw new Error('Only the meeting host can clear this whiteboard.');
			if (window.confirm('Clear the current whiteboard page for everyone?')) room.cleanCurrentScene();
		}
		if (action === 'export') {
			const { cameraState, sceneState } = room.state;
			const width = Math.round(cameraState.width);
			const height = Math.round(cameraState.height);
			if (width <= 0 || height <= 0 || !sceneState.scenePath) throw new Error('Agora could not read the current whiteboard view.');
			const canvas = document.createElement('canvas');
			canvas.width = width;
			canvas.height = height;
			const context = canvas.getContext('2d');
			if (!context) throw new Error('Could not prepare the whiteboard image export.');
			await room.screenshotToCanvasAsync(
				context,
				sceneState.scenePath,
				width,
				height,
				cameraState,
			);
			const image = await new Promise((resolve, reject) => {
				canvas.toBlob((blob) => blob ? resolve(blob) : reject(new Error('Could not export the whiteboard image.')), 'image/png');
			});
			downloadBlob(image, `meetmind-whiteboard-${state.meetingId}.png`);
		}
	}

	document.addEventListener('click', async (event) => {
		const retryButton = event.target.closest('[data-whiteboard-retry]');
		if (retryButton) {
			retryButton.disabled = true;
			try {
				await disconnectWhiteboard();
				await joinWhiteboard();
			} catch { }
			finally { retryButton.disabled = false; }
			return;
		}

		const aiButton = event.target.closest('[data-ai-agent-toggle]');
		if (aiButton) {
			aiButton.disabled = true;
			try {
				const running = await toggleAiAgent();
				const status = document.querySelector('#aiAgentStatus');
				if (status) status.textContent = running ? 'AI assistant is connected to the meeting.' : 'AI assistant is stopped.';
			} catch (error) {
				const status = document.querySelector('#aiAgentStatus');
				if (status) status.textContent = error.message;
			} finally {
				aiButton.disabled = false;
			}
			return;
		}

		const toolButton = event.target.closest('[data-whiteboard-tool]');
		if (toolButton) {
			try {
				await applyTool(toolButton.dataset.whiteboardTool);
			} catch (error) {
				setWhiteboardStatus(error.message, 'error', true);
			}
			return;
		}

		const actionButton = event.target.closest('[data-whiteboard-action]');
		if (actionButton) {
			actionButton.disabled = true;
			try {
				await handleWhiteboardAction(actionButton.dataset.whiteboardAction);
			} catch (error) {
				setWhiteboardStatus(error.message, 'error', true);
			} finally {
				actionButton.disabled = false;
			}
		}
	});

	document.addEventListener('change', (event) => {
		if (!['whiteboardColor', 'whiteboardWidth'].includes(event.target.id) || !state.whiteboard?.isWritable) return;
		applyTool(state.currentTool).catch((error) => setWhiteboardStatus(error.message, 'error', true));
	});

	window.MeetingAgoraTools = {
		configure,
		joinWhiteboard,
		disconnectWhiteboard,
		setWhiteboardCanManage,
		refreshAiState,
		setAiState,
	};
})();
