from collections import defaultdict
from uuid import UUID

from fastapi import WebSocket


class DirectChatConnectionManager:
    def __init__(self) -> None:
        self._connections: dict[UUID, dict[UUID, set[WebSocket]]] = defaultdict(lambda: defaultdict(set))

    async def connect(self, conversation_id: UUID, user_id: UUID, websocket: WebSocket) -> None:
        await websocket.accept()
        self._connections[conversation_id][user_id].add(websocket)

    def disconnect(self, conversation_id: UUID, user_id: UUID, websocket: WebSocket) -> None:
        user_connections = self._connections.get(conversation_id, {}).get(user_id)
        if not user_connections:
            return
        user_connections.discard(websocket)
        if not user_connections:
            self._connections[conversation_id].pop(user_id, None)
        if not self._connections.get(conversation_id):
            self._connections.pop(conversation_id, None)

    async def broadcast(
        self,
        conversation_id: UUID,
        message: dict,
        *,
        exclude_user_id: UUID | None = None,
    ) -> None:
        stale_connections: list[tuple[UUID, WebSocket]] = []
        for user_id, connections in list(self._connections.get(conversation_id, {}).items()):
            if user_id == exclude_user_id:
                continue
            for websocket in list(connections):
                try:
                    await websocket.send_json(message)
                except Exception:
                    stale_connections.append((user_id, websocket))
        for user_id, websocket in stale_connections:
            self.disconnect(conversation_id, user_id, websocket)


direct_chat_manager = DirectChatConnectionManager()
