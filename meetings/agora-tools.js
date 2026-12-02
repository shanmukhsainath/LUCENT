(() => {
	'use strict';

	const state = {
		apiUrl: '',
		token: '',
		meetingId: '',
		meetingName: 'Meeting',
		userName: 'Meeting participant',
		aiRunning: false,
		whiteboard: null,
		whiteboardPromise: null,
		whiteboardResizeObserver: null,
		whiteboardCanManage: false,
		whiteboardIsHost: false,
		whiteboardCanExport: false,
		whiteboardShared: false,
		whiteboardAllowParticipantEditing: false,
		whiteboardAllowParticipantExport: false,
		whiteboardExporting: false,
		whiteboardParticipantCount: 0,
		whiteboardPresenceKnown: false,
		onWhiteboardPresence: () => {},
		currentTool: 'pencil',
		onAiState: () => {},
	};

	function configure({ apiUrl, token, meetingId, meetingName, userName, onAiState, onWhiteboardPresence }) {
		state.apiUrl = apiUrl;
		state.token = token;
		state.meetingId = meetingId;
		state.meetingName = meetingName || 'Meeting';
		state.userName = userName || 'Meeting participant';
		state.onAiState = onAiState || (() => {});
		state.onWhiteboardPresence = onWhiteboardPresence || (() => {});
	}

	async function request(path, method = 'GET', body) {
		const response = await fetch(`${state.apiUrl}${path}`, {
			method,
			headers: {
				Authorization: `Bearer ${state.token}`,
				...(body ? { 'Content-Type': 'application/json' } : {}),
			},
			body: body ? JSON.stringify(body) : undefined,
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
		const onlineCount = state.whiteboardPresenceKnown ? state.whiteboardParticipantCount : members.length;
		container.innerHTML = `<span class="whiteboard-online-count">${onlineCount} connected</span><div class="whiteboard-avatar-stack">${names.map((name) => `<span class="whiteboard-avatar" title="${escapeHtml(name)}">${escapeHtml(name.split(/\s+/).filter(Boolean).slice(0, 2).map((part) => part[0]).join('').toUpperCase() || 'MM')}</span>`).join('')}${extra ? `<span class="whiteboard-avatar whiteboard-avatar-more">+${extra}</span>` : ''}</div>`;
	}

	function notifyWhiteboardPresence(connected) {
		state.onWhiteboardPresence(Boolean(connected));
	}

	function updateWhiteboardControls() {
		const room = state.whiteboard;
		const canWrite = Boolean(state.whiteboardShared && room?.isWritable);
		document.querySelectorAll('[data-whiteboard-edit]').forEach((control) => {
			control.disabled = !canWrite || (
				control.hasAttribute('data-whiteboard-host-action') && !state.whiteboardCanManage
			);
		});
		document.querySelectorAll('[data-whiteboard-action="zoom-in"], [data-whiteboard-action="zoom-out"], [data-whiteboard-action="fit"]').forEach((control) => {
			control.disabled = !state.whiteboardShared || !room;
		});
		const exportButton = document.querySelector('[data-whiteboard-action="export"]');
		if (exportButton) {
			const canExport = state.whiteboardCanExport;
			exportButton.hidden = !canExport;
			exportButton.disabled = !state.whiteboardShared || !room || !canExport || state.whiteboardExporting;
		}
		document.querySelectorAll('[data-whiteboard-export-format]').forEach((button) => {
			button.disabled = state.whiteboardExporting;
		});
		const toolbar = document.querySelector('.whiteboard-toolbar-wrap');
		if (toolbar) toolbar.hidden = !state.whiteboardShared;
		const shareButton = document.querySelector('[data-whiteboard-share-toggle]');
		if (shareButton) {
			shareButton.hidden = !state.whiteboardCanManage;
			shareButton.textContent = state.whiteboardShared ? 'Stop sharing' : 'Share with participants';
			shareButton.setAttribute('aria-pressed', String(state.whiteboardShared));
		}
		const editControl = document.querySelector('[data-whiteboard-permission]');
		if (editControl) {
			editControl.checked = state.whiteboardAllowParticipantEditing;
			editControl.disabled = !state.whiteboardCanManage;
			editControl.closest('label')?.toggleAttribute('hidden', !state.whiteboardCanManage);
		}
		const exportControl = document.querySelector('[data-whiteboard-export-permission]');
		if (exportControl) {
			exportControl.checked = state.whiteboardAllowParticipantExport;
			exportControl.disabled = !state.whiteboardIsHost;
			exportControl.closest('label')?.toggleAttribute('hidden', !state.whiteboardIsHost);
		}
	}

	async function refreshWhiteboardAccess() {
		const access = await request(`/api/meetings/${encodeURIComponent(state.meetingId)}/whiteboard/access`);
		await setWhiteboardAccess(access);
		return access;
	}

	async function setWhiteboardAccess(access) {
		const permissionChanged = state.whiteboardAllowParticipantEditing
			!== Boolean(access.allow_participant_editing);
		state.whiteboardShared = Boolean(access.shared);
		if ('can_manage' in access) state.whiteboardCanManage = Boolean(access.can_manage);
		if ('is_host' in access) state.whiteboardIsHost = Boolean(access.is_host);
		state.whiteboardAllowParticipantEditing = Boolean(access.allow_participant_editing);
		state.whiteboardAllowParticipantExport = Boolean(access.allow_participant_export);
		state.whiteboardCanExport = state.whiteboardIsHost || state.whiteboardAllowParticipantExport;
		if (Number.isInteger(access.connected_count)) {
			state.whiteboardParticipantCount = access.connected_count;
			state.whiteboardPresenceKnown = true;
		}
		updateWhiteboardControls();
		if (!state.whiteboardShared) {
			await disconnectWhiteboard();
			setWhiteboardStatus(
				state.whiteboardCanManage
					? 'Sharing is off. Your whiteboard content is saved.'
					: 'The host has stopped sharing the whiteboard.',
				'stopped',
			);
		} else if (permissionChanged && state.whiteboard) {
			await disconnectWhiteboard();
			await joinWhiteboard();
		}
		renderCollaborators(state.whiteboard?.state?.roomMembers || []);
	}

	function setWhiteboardParticipantCount(count) {
		if (!Number.isInteger(count) || count < 0) return;
		state.whiteboardParticipantCount = count;
		state.whiteboardPresenceKnown = true;
		renderCollaborators(state.whiteboard?.state?.roomMembers || []);
	}

	async function toggleWhiteboardSharing() {
		if (!state.whiteboardCanManage) throw new Error('Only the meeting host can change whiteboard sharing.');
		const result = await request(
			`/api/meetings/${encodeURIComponent(state.meetingId)}/whiteboard/sharing`,
			'PATCH',
			{ shared: !state.whiteboardShared },
		);
		await setWhiteboardAccess({ ...result, can_manage: true, is_host: true });
		return state.whiteboardShared;
	}

	async function updateParticipantEditing(allowEditing) {
		if (!state.whiteboardCanManage) throw new Error('Only the meeting host can change whiteboard permissions.');
		const result = await request(
			`/api/meetings/${encodeURIComponent(state.meetingId)}/whiteboard/permissions`,
			'PATCH',
			{ allow_participant_editing: allowEditing },
		);
		await setWhiteboardAccess({ ...result, can_manage: true });
	}

	async function updateParticipantExport(allowExport) {
		if (!state.whiteboardCanManage) throw new Error('Only the meeting host can change whiteboard permissions.');
		const result = await request(
			`/api/meetings/${encodeURIComponent(state.meetingId)}/whiteboard/permissions`,
			'PATCH',
			{ allow_participant_export: allowExport },
		);
		await setWhiteboardAccess({ ...result, can_manage: true });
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
		if (!state.whiteboardShared) {
			setWhiteboardStatus(
				state.whiteboardCanManage
					? 'Share with participants to open the whiteboard.'
					: 'The host has stopped sharing the whiteboard.',
				'stopped',
			);
			return null;
		}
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
					if (phase === 'connected') {
						setWhiteboardStatus('Whiteboard is being shared · live changes are syncing.', 'connected');
						notifyWhiteboardPresence(true);
					}
					else if (phase === 'reconnecting') setWhiteboardStatus('Connection interrupted · Agora is reconnecting…', 'reconnecting');
					else if (phase === 'connecting') setWhiteboardStatus('Connecting to Agora Whiteboard…', 'connecting');
					else if (phase === 'disconnected') {
						notifyWhiteboardPresence(false);
						setWhiteboardStatus('Connection lost · reconnect to continue.', 'error', true);
					}
				},
				onDisconnectWithError(error) {
					notifyWhiteboardPresence(false);
					setWhiteboardStatus(error?.message || 'Connection lost · reconnect to continue.', 'error', true);
				},
				onKickedWithReason() {
					notifyWhiteboardPresence(false);
					setWhiteboardStatus('Your whiteboard access ended. Rejoin the meeting to reconnect.', 'error', true);
				},
				onRoomStateChanged(change) { if (change.roomMembers) renderCollaborators(change.roomMembers); },
			});
			state.whiteboard = room;
			state.whiteboardCanManage = Boolean(credentials.can_manage);
			state.whiteboardIsHost = Boolean(credentials.is_host);
			state.whiteboardAllowParticipantExport = Boolean(credentials.allow_participant_export);
			state.whiteboardCanExport = state.whiteboardIsHost || state.whiteboardAllowParticipantExport;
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
			updateWhiteboardControls();
			renderCollaborators(room.state?.roomMembers || []);
			notifyWhiteboardPresence(true);
			setWhiteboardStatus(
				room.isWritable ? 'Whiteboard is being shared · live changes are syncing.' : 'Whiteboard is being shared · view only.',
				'connected',
			);
			return room;
		})();
		try { return await state.whiteboardPromise; }
		catch (error) {
			notifyWhiteboardPresence(false);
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
		if (room) notifyWhiteboardPresence(false);
		if (room) await room.disconnect();
		updateWhiteboardControls();
	}

	function setWhiteboardCanManage(canManage) {
		state.whiteboardCanManage = Boolean(canManage);
		updateWhiteboardControls();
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
		link.hidden = true;
		document.body.append(link);
		try {
			link.click();
		} finally {
			link.remove();
			window.setTimeout(() => URL.revokeObjectURL(url), 1000);
		}
	}

	function canvasToBlob(canvas, mimeType, quality) {
		return new Promise((resolve, reject) => {
			canvas.toBlob((blob) => {
				if (blob) resolve(blob);
				else reject(new Error('Could not create the whiteboard image.'));
			}, mimeType, quality);
		});
	}

	async function imagePdfFromCanvas(canvas) {
		const imageBlob = await canvasToBlob(canvas, 'image/jpeg', 0.96);
		const imageBytes = new Uint8Array(await imageBlob.arrayBuffer());
		const width = canvas.width;
		const height = canvas.height;
		const pageScale = 842 / Math.max(width, height);
		const pageWidth = Number((width * pageScale).toFixed(2));
		const pageHeight = Number((height * pageScale).toFixed(2));
		const encoder = new TextEncoder();
		const chunks = [];
		const offsets = [];
		let byteOffset = 0;
		const append = (data) => {
			const bytes = typeof data === 'string' ? encoder.encode(data) : data;
			chunks.push(bytes);
			byteOffset += bytes.byteLength;
		};
		const addObject = (id, writeBody) => {
			offsets[id] = byteOffset;
			append(`${id} 0 obj\n`);
			writeBody();
			append('\nendobj\n');
		};

		append('%PDF-1.4\n');
		addObject(1, () => append('<< /Type /Catalog /Pages 2 0 R >>'));
		addObject(2, () => append('<< /Type /Pages /Kids [3 0 R] /Count 1 >>'));
		addObject(3, () => append(
			`<< /Type /Page /Parent 2 0 R /MediaBox [0 0 ${pageWidth} ${pageHeight}] `
			+ '/Resources << /XObject << /Im0 4 0 R >> >> /Contents 5 0 R >>',
		));
		addObject(4, () => {
			append(
				`<< /Type /XObject /Subtype /Image /Width ${width} /Height ${height} `
				+ `/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length ${imageBytes.length} >>\nstream\n`,
			);
			append(imageBytes);
			append('\nendstream');
		});
		const content = encoder.encode(`q\n${pageWidth} 0 0 ${pageHeight} 0 0 cm\n/Im0 Do\nQ`);
		addObject(5, () => {
			append(`<< /Length ${content.length} >>\nstream\n`);
			append(content);
			append('\nendstream');
		});

		const xrefOffset = byteOffset;
		append(`xref\n0 ${offsets.length}\n0000000000 65535 f \n`);
		for (let index = 1; index < offsets.length; index += 1) {
			append(`${String(offsets[index]).padStart(10, '0')} 00000 n \n`);
		}
		append(
			`trailer\n<< /Size ${offsets.length} /Root 1 0 R >>\nstartxref\n${xrefOffset}\n%%EOF`,
		);
		return new Blob(chunks, { type: 'application/pdf' });
	}

	function whiteboardFilename(format) {
		const meetingName = String(state.meetingName || 'Meeting')
			.normalize('NFKD')
			.replace(/[\u0300-\u036f]/g, '')
			.replace(/[^a-z0-9_-]+/gi, '_')
			.replace(/_+/g, '_')
			.replace(/^_+|_+$/g, '')
			.slice(0, 80) || 'Meeting';
		const date = new Date().toISOString().slice(0, 10);
		return `LUCENT_Whiteboard_${meetingName}_${date}.${format}`;
	}

	function setWhiteboardExportStatus(message, stateName = 'info') {
		const status = document.querySelector('[data-whiteboard-export-status]');
		if (!status) return;
		status.textContent = message;
		status.dataset.state = stateName;
		status.hidden = !message;
	}

	function openWhiteboardExportMenu() {
		const dialog = document.querySelector('[data-whiteboard-export-dialog]');
		if (!dialog || dialog.open || state.whiteboardExporting) return;
		setWhiteboardExportStatus('');
		dialog.showModal();
	}

	async function exportWhiteboard(format) {
		if (!['png', 'pdf'].includes(format)) throw new Error('Choose a supported export format.');
		if (state.whiteboardExporting) return;
		const permitted = state.whiteboardCanExport;
		if (!state.whiteboardShared || !state.whiteboard || !permitted) {
			throw new Error('Whiteboard export is not allowed.');
		}

		state.whiteboardExporting = true;
		const dialog = document.querySelector('[data-whiteboard-export-dialog]');
		dialog?.setAttribute('aria-busy', 'true');
		setWhiteboardExportStatus(`Preparing ${format.toUpperCase()} download…`, 'loading');
		updateWhiteboardControls();
		try {
			const access = await request(
				`/api/meetings/${encodeURIComponent(state.meetingId)}/whiteboard/export-access`,
			);
			if (!access.allowed) throw new Error('The host has not allowed whiteboard export.');
			const room = state.whiteboard;
			const { cameraState, sceneState } = room.state;
			const width = Math.round(cameraState?.width || 0);
			const height = Math.round(cameraState?.height || 0);
			if (width <= 0 || height <= 0 || !sceneState?.scenePath) {
				throw new Error('Agora could not read the current whiteboard view.');
			}

			const ratio = Math.min(2, Math.sqrt(12000000 / (width * height)));
			const canvas = document.createElement('canvas');
			canvas.width = Math.max(1, Math.round(width * ratio));
			canvas.height = Math.max(1, Math.round(height * ratio));
			const context = canvas.getContext('2d');
			if (!context) throw new Error('Could not prepare the whiteboard image export.');
			context.fillStyle = '#fff';
			context.fillRect(0, 0, canvas.width, canvas.height);
			await room.screenshotToCanvasAsync(
				context,
				sceneState.scenePath,
				width,
				height,
				cameraState,
				ratio,
				12000,
			);
			const blob = format === 'png'
				? await canvasToBlob(canvas, 'image/png')
				: await imagePdfFromCanvas(canvas);
			downloadBlob(blob, whiteboardFilename(format));
			dialog?.close();
			setWhiteboardStatus(`${format.toUpperCase()} download started.`, 'connected');
		} catch (error) {
			const message = error.message || 'Could not export the whiteboard.';
			setWhiteboardExportStatus(`Export failed: ${message}`, 'error');
			setWhiteboardStatus(`Export failed: ${message}`, 'connected');
		} finally {
			state.whiteboardExporting = false;
			dialog?.removeAttribute('aria-busy');
			updateWhiteboardControls();
		}
	}

	async function handleWhiteboardAction(action) {
		const room = await joinWhiteboard();
		if (!room.isWritable && !['zoom-in', 'zoom-out', 'fit'].includes(action)) throw new Error('This whiteboard is read-only for your role.');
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
	}

	document.addEventListener('click', async (event) => {
		const exportTrigger = event.target.closest('[data-whiteboard-action="export"]');
		if (exportTrigger) {
			openWhiteboardExportMenu();
			return;
		}

		const exportCancel = event.target.closest('[data-whiteboard-export-cancel]');
		if (exportCancel) {
			document.querySelector('[data-whiteboard-export-dialog]')?.close();
			return;
		}

		const exportFormat = event.target.closest('[data-whiteboard-export-format]');
		if (exportFormat) {
			try {
				await exportWhiteboard(exportFormat.dataset.whiteboardExportFormat);
			} catch (error) {
				const message = error.message || 'Could not export the whiteboard.';
				setWhiteboardExportStatus(`Export failed: ${message}`, 'error');
				setWhiteboardStatus(`Export failed: ${message}`, 'connected');
			}
			return;
		}

		const shareButton = event.target.closest('[data-whiteboard-share-toggle]');
		if (shareButton) {
			shareButton.disabled = true;
			try {
				const shared = await toggleWhiteboardSharing();
				if (shared) await joinWhiteboard();
			} catch (error) {
				setWhiteboardStatus(error.message || 'Could not change whiteboard sharing.', 'error', true);
			} finally {
				shareButton.disabled = false;
				updateWhiteboardControls();
			}
			return;
		}

		const retryButton = event.target.closest('[data-whiteboard-retry]');
		if (retryButton) {
			retryButton.disabled = true;
			try {
				await disconnectWhiteboard();
				await joinWhiteboard();
			} catch (error) {
				setWhiteboardStatus(error.message || 'Could not reconnect to the whiteboard.', 'error', true);
			}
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
		const permissionControl = event.target.closest('[data-whiteboard-permission]');
		if (permissionControl) {
			permissionControl.disabled = true;
			updateParticipantEditing(permissionControl.checked)
				.catch((error) => {
					permissionControl.checked = state.whiteboardAllowParticipantEditing;
					setWhiteboardStatus(error.message || 'Could not update whiteboard permissions.', 'error', true);
				})
				.finally(() => updateWhiteboardControls());
			return;
		}
		const exportPermissionControl = event.target.closest('[data-whiteboard-export-permission]');
		if (exportPermissionControl) {
			exportPermissionControl.disabled = true;
			updateParticipantExport(exportPermissionControl.checked)
				.catch((error) => {
					exportPermissionControl.checked = state.whiteboardAllowParticipantExport;
					setWhiteboardStatus(error.message || 'Could not update whiteboard export permissions.', 'error', true);
				})
				.finally(() => updateWhiteboardControls());
			return;
		}
		if (!['whiteboardColor', 'whiteboardWidth'].includes(event.target.id) || !state.whiteboard?.isWritable) return;
		applyTool(state.currentTool).catch((error) => setWhiteboardStatus(error.message, 'error', true));
	});

	window.MeetingAgoraTools = {
		configure,
		joinWhiteboard,
		disconnectWhiteboard,
		setWhiteboardCanManage,
		refreshWhiteboardAccess,
		setWhiteboardAccess,
		setWhiteboardParticipantCount,
		isWhiteboardConnected: () => Boolean(state.whiteboard),
		refreshAiState,
		setAiState,
	};
})();
