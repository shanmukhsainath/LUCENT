(() => {
	'use strict';

	const state = {
		apiUrl: '',
		token: '',
		meetingId: '',
		aiRunning: false,
		whiteboard: null,
		whiteboardPromise: null,
		currentTool: 'pencil',
		onAiState: () => {},
	};

	function configure({ apiUrl, token, meetingId, onAiState }) {
		state.apiUrl = apiUrl;
		state.token = token;
		state.meetingId = meetingId;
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

	function setWhiteboardStatus(message, isError = false) {
		const status = document.querySelector('#whiteboardStatus');
		if (!status) return;
		status.textContent = message;
		status.dataset.state = isError ? 'error' : 'ready';
	}

	async function joinWhiteboard() {
		if (state.whiteboard) return state.whiteboard;
		if (state.whiteboardPromise) return state.whiteboardPromise;
		state.whiteboardPromise = (async () => {
			setWhiteboardStatus('Connecting to Agora Whiteboard…');
			const credentials = await request(
				`/api/meetings/${encodeURIComponent(state.meetingId)}/whiteboard/token`,
			);
			if (!window.WhiteWebSdk) throw new Error('Agora Whiteboard SDK did not load. Check your connection and retry.');
			const sdk = new window.WhiteWebSdk({
				appIdentifier: credentials.app_identifier,
				region: credentials.region,
			});
			const room = await sdk.joinRoom({
				uuid: credentials.room_uuid,
				uid: credentials.uid,
				roomToken: credentials.room_token,
				floatBar: false,
			});
			state.whiteboard = room;
			const canvas = document.querySelector('#whiteboardCanvas');
			if (!canvas) throw new Error('Whiteboard canvas is not available.');
			room.bindHtmlElement(canvas);
			if (room.isWritable) {
				state.currentTool = 'pencil';
				room.setMemberState({
					currentApplianceName: 'pencil',
					strokeColor: [13, 143, 131],
					strokeWidth: 4,
					textSize: 24,
				});
			}
			const writable = credentials.role === 'writer' && room.isWritable;
			document.querySelectorAll('[data-whiteboard-edit]').forEach((control) => {
				control.disabled = !writable;
			});
			setWhiteboardStatus(
				writable ? 'Connected · changes sync live and are saved automatically.' : 'Connected · view only.',
			);
			return room;
		})();
		try {
			return await state.whiteboardPromise;
		} catch (error) {
			state.whiteboardPromise = null;
			setWhiteboardStatus(error.message, true);
			throw error;
		}
	}

	function currentMemberState() {
		const color = document.querySelector('#whiteboardColor')?.value || '#0d8f83';
		const strokeWidth = Number(document.querySelector('#whiteboardWidth')?.value) || 4;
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
		if (!room.isWritable && action !== 'export') throw new Error('This whiteboard is read-only for your role.');
		if (action === 'undo') room.undo();
		if (action === 'redo') room.redo();
		if (action === 'clear' && window.confirm('Clear the current whiteboard page for everyone?')) room.cleanCurrentScene();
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
				setWhiteboardStatus(error.message, true);
			}
			return;
		}

		const actionButton = event.target.closest('[data-whiteboard-action]');
		if (actionButton) {
			actionButton.disabled = true;
			try {
				await handleWhiteboardAction(actionButton.dataset.whiteboardAction);
			} catch (error) {
				setWhiteboardStatus(error.message, true);
			} finally {
				actionButton.disabled = false;
			}
		}
	});

	document.addEventListener('change', (event) => {
		if (!['whiteboardColor', 'whiteboardWidth'].includes(event.target.id) || !state.whiteboard?.isWritable) return;
		applyTool(state.currentTool).catch((error) => setWhiteboardStatus(error.message, true));
	});

	window.MeetingAgoraTools = {
		configure,
		joinWhiteboard,
		refreshAiState,
		setAiState,
	};
})();
