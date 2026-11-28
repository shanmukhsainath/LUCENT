import unittest
from types import SimpleNamespace
from uuid import uuid4

from fastapi import HTTPException

from app.api.chat import _authorized_conversation, create_chat_conversation, search_chat_users
from app.core.security import websocket_access_token
from app.realtime.direct_chat_manager import DirectChatConnectionManager
from app.schemas.chat import ChatConversationCreateRequest


class FakeSession:
    def scalar(self, _statement):
        return None


class FakeWebSocket:
    def __init__(self):
        self.messages = []
        self.accepted = False

    async def accept(self):
        self.accepted = True

    async def send_json(self, message):
        self.messages.append(message)


class DirectChatTests(unittest.IsolatedAsyncioTestCase):
    def test_websocket_token_requires_the_application_subprotocol(self):
        socket = SimpleNamespace(scope={"subprotocols": ["meetmind-chat", "bearer.test-token"]})

        self.assertEqual(websocket_access_token(socket, "meetmind-chat"), "test-token")
        self.assertIsNone(websocket_access_token(socket, "meetmind"))

    async def test_non_members_cannot_load_a_conversation(self):
        with self.assertRaises(HTTPException) as raised:
            _authorized_conversation(uuid4(), SimpleNamespace(id=uuid4()), FakeSession())

        self.assertEqual(raised.exception.status_code, 404)

    async def test_creator_cannot_start_a_chat_with_only_themselves(self):
        current_user = SimpleNamespace(id=uuid4())

        with self.assertRaises(HTTPException) as raised:
            create_chat_conversation(
                ChatConversationCreateRequest(participant_ids=[current_user.id]),
                current_user,
                FakeSession(),
            )

        self.assertEqual(raised.exception.status_code, 422)

    async def test_user_search_requires_two_characters(self):
        users = search_chat_users(SimpleNamespace(id=uuid4()), FakeSession(), query=" a ")

        self.assertEqual(users, [])

    async def test_live_events_are_isolated_by_conversation_and_sender(self):
        manager = DirectChatConnectionManager()
        conversation_id = uuid4()
        sender_id = uuid4()
        recipient_id = uuid4()
        other_conversation_id = uuid4()
        sender_socket = FakeWebSocket()
        recipient_socket = FakeWebSocket()
        unrelated_socket = FakeWebSocket()
        await manager.connect(conversation_id, sender_id, sender_socket)
        await manager.connect(conversation_id, recipient_id, recipient_socket)
        await manager.connect(other_conversation_id, recipient_id, unrelated_socket)

        await manager.broadcast(
            conversation_id,
            {"type": "TYPING"},
            exclude_user_id=sender_id,
        )

        self.assertEqual(sender_socket.messages, [])
        self.assertEqual(recipient_socket.messages, [{"type": "TYPING"}])
        self.assertEqual(unrelated_socket.messages, [])

        manager.disconnect(conversation_id, sender_id, sender_socket)
        manager.disconnect(conversation_id, recipient_id, recipient_socket)
        manager.disconnect(other_conversation_id, recipient_id, unrelated_socket)
