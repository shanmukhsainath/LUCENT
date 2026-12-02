from collections import defaultdict
from uuid import UUID

from fastapi import WebSocket


class DirectChatConnectionManager:
    def __init__(self) -> None:
        self._connections: dict[UUID, dict[UUID, set[WebSocket]]] = defaultdict(lambda: defaultdict(set))
        self._inbox_connections: dict[UUID, set[WebSocket]] = defaultdict(set)

    def is_user_online(self, user_id: UUID) -> bool:
        return bool(self._inbox_connections.get(user_id)) or any(
            user_id in users and users[user_id] for users in self._connections.values()
        )

    async def connect_inbox(self, user_id: UUID, websocket: WebSocket, *, subprotocol: str) -> None:
        await websocket.accept(subprotocol=subprotocol)
        self._inbox_connections[user_id].add(websocket)

    def disconnect_inbox(self, user_id: UUID, websocket: WebSocket) -> None:
        connections = self._inbox_connections.get(user_id)
        if not connections:
            return
        connections.discard(websocket)
        if not connections:
            self._inbox_connections.pop(user_id, None)

    async def notify_user(self, user_id: UUID, message: dict) -> bool:
        delivered = False
        for websocket in list(self._inbox_connections.get(user_id, set())):
            try:
                await websocket.send_json(message)
                delivered = True
            except Exception:
                self.disconnect_inbox(user_id, websocket)
        return delivered

    async def notify_users(
        self,
        user_ids: set[UUID] | list[UUID],
        message: dict,
        *,
        exclude_user_id: UUID | None = None,
    ) -> int:
        delivered_users = 0
        for user_id in set(user_ids):
            if user_id == exclude_user_id:
                continue
            if await self.notify_user(user_id, message):
                delivered_users += 1
        return delivered_users

    def is_connected(self, conversation_id: UUID, user_id: UUID) -> bool:
        return bool(self._connections.get(conversation_id, {}).get(user_id))

    async def close_user(self, conversation_id: UUID, user_id: UUID, code: int = 4403) -> None:
        sockets = list(self._connections.get(conversation_id, {}).get(user_id, set()))
        for websocket in sockets:
            self.disconnect(conversation_id, user_id, websocket)
            try:
                await websocket.close(code=code, reason="Conversation access changed")
            except Exception:
                pass

    async def send_to_user(self, conversation_id: UUID, user_id: UUID, message: dict) -> None:
        for websocket in list(self._connections.get(conversation_id, {}).get(user_id, set())):
            try:
                await websocket.send_json(message)
            except Exception:
                self.disconnect(conversation_id, user_id, websocket)

    async def connect(
        self, conversation_id: UUID, user_id: UUID, websocket: WebSocket, *, subprotocol: str | None = None
    ) -> None:
        if subprotocol:
            await websocket.accept(subprotocol=subprotocol)
        else:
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
        include_user_ids: set[UUID] | None = None,
    ) -> int:
        stale_connections: list[tuple[UUID, WebSocket]] = []
        delivered_users: set[UUID] = set()
        for user_id, connections in list(self._connections.get(conversation_id, {}).items()):
            if user_id == exclude_user_id:
                continue
            if include_user_ids is not None and user_id not in include_user_ids:
                continue
            for websocket in list(connections):
                try:
                    await websocket.send_json(message)
                    delivered_users.add(user_id)
                except Exception:
                    stale_connections.append((user_id, websocket))
        for user_id, websocket in stale_connections:
            self.disconnect(conversation_id, user_id, websocket)
        return len(delivered_users)


direct_chat_manager = DirectChatConnectionManager()
