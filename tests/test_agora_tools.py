import base64
import hashlib
import hmac
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from urllib.parse import parse_qs
from uuid import UUID, uuid4

from fastapi import HTTPException

from app.api.meetings import get_whiteboard_export_access, get_whiteboard_token
from app.models import MeetingStatus, ParticipantRole
from app.services.agora_products import (
    AgoraIntegrationError,
    issue_whiteboard_credentials,
    set_whiteboard_permissions,
    set_whiteboard_sharing,
    start_conversational_ai,
    _whiteboard_token,
)


class FakeResponse:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self.payload = payload

    def json(self):
        return self.payload


class FakeAgoraClient:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.requests = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, _exc_type, _exc_value, _traceback):
        return None

    async def post(self, url, *, headers, json):
        self.requests.append({"url": url, "headers": headers, "json": json})
        return next(self.responses)

    async def request(self, method, url, *, headers, json):
        self.requests.append(
            {"method": method, "url": url, "headers": headers, "json": json}
        )
        return next(self.responses)


class AgoraToolsTests(unittest.IsolatedAsyncioTestCase):
    async def test_ai_agent_uses_server_credentials_and_subscribes_to_the_host(self):
        meeting_id = uuid4()
        host_id = uuid4()
        meeting = SimpleNamespace(id=meeting_id)
        settings_row = SimpleNamespace(agora_ai_agent_id=None)
        client = FakeAgoraClient([FakeResponse(200, {"agent_id": "agent-123"})])
        db = SimpleNamespace(commit=Mock())

        with (
            patch("app.services.agora_products._meeting_settings", return_value=settings_row),
            patch("app.services.agora_products._require_conversational_ai"),
            patch("app.services.agora_products._require_core_agora", return_value=("app-id", "certificate")),
            patch("app.services.agora_products._ai_agent_token", return_value="rtc-token"),
            patch(
                "app.services.agora_products._conversational_ai_headers",
                return_value={"Authorization": "Basic test"},
            ),
            patch("app.services.agora_products.httpx.AsyncClient", return_value=client),
            patch("app.services.agora_products.settings.llm_base_url", "https://llm.example/v1"),
            patch("app.services.agora_products.settings.llm_api_key", "server-only-key"),
            patch("app.services.agora_products.settings.llm_model", "test-model"),
        ):
            result = await start_conversational_ai(meeting, host_id, db)

        request = client.requests[0]
        properties = request["json"]["properties"]
        self.assertEqual(result, {"agent_id": "agent-123", "status": "RUNNING"})
        self.assertEqual(request["headers"]["Authorization"], "Basic test")
        self.assertEqual(properties["token"], "rtc-token")
        self.assertEqual(properties["agent_rtc_uid"], f"ai_{meeting_id.hex}")
        self.assertEqual(properties["remote_rtc_uids"], [str(host_id)])
        self.assertTrue(properties["enable_string_uid"])
        self.assertEqual(properties["llm"]["api_key"], "server-only-key")
        self.assertEqual(settings_row.agora_ai_agent_id, "agent-123")
        db.commit.assert_called_once()

    async def test_whiteboard_room_token_uses_meeting_room_and_reader_role(self):
        meeting = SimpleNamespace(id=uuid4(), meeting_type="broadcast")
        user_id = uuid4()
        settings_row = SimpleNamespace(
            agora_whiteboard_uuid="whiteboard-uuid",
            agora_whiteboard_closed=False,
            agora_whiteboard_shared=True,
            agora_whiteboard_allow_participant_editing=False,
            agora_whiteboard_allow_participant_export=False,
        )
        db = SimpleNamespace(scalar=Mock(return_value=ParticipantRole.viewer))

        with (
            patch("app.services.agora_products._meeting_settings", return_value=settings_row),
            patch("app.services.agora_products._require_whiteboard", return_value=("app-identifier", "access", "secret")),
        ):
            credentials = await issue_whiteboard_credentials(meeting, user_id, db)

        self.assertEqual(credentials["room_uuid"], "whiteboard-uuid")
        self.assertTrue(credentials["room_token"].startswith("NETLESSROOM_"))
        self.assertEqual(credentials["role"], "reader")
        self.assertFalse(credentials["is_host"])
        self.assertFalse(credentials["allow_participant_export"])
        self.assertEqual(credentials["uid"], str(user_id))
        token_data = parse_qs(
            base64.urlsafe_b64decode(credentials["room_token"].removeprefix("NETLESSROOM_") + "==").decode()
        )
        self.assertEqual(token_data["uuid"], ["whiteboard-uuid"])
        self.assertEqual(token_data["role"], ["2"])
        self.assertNotIn("access", token_data)

    async def test_whiteboard_room_token_is_writer_when_host_allows_participant_editing(self):
        meeting = SimpleNamespace(id=uuid4(), meeting_type="online")
        settings_row = SimpleNamespace(
            agora_whiteboard_uuid="whiteboard-uuid",
            agora_whiteboard_closed=False,
            agora_whiteboard_shared=True,
            agora_whiteboard_allow_participant_editing=True,
            agora_whiteboard_allow_participant_export=False,
        )
        db = SimpleNamespace(scalar=Mock(return_value=ParticipantRole.participant))

        with (
            patch("app.services.agora_products._meeting_settings", return_value=settings_row),
            patch("app.services.agora_products._require_whiteboard", return_value=("app-identifier", "access", "secret")),
        ):
            credentials = await issue_whiteboard_credentials(meeting, uuid4(), db)

        self.assertEqual(credentials["role"], "writer")

    async def test_whiteboard_room_token_is_rejected_when_host_stops_sharing(self):
        meeting = SimpleNamespace(id=uuid4(), meeting_type="online")
        settings_row = SimpleNamespace(
            agora_whiteboard_uuid="whiteboard-uuid",
            agora_whiteboard_closed=False,
            agora_whiteboard_shared=False,
            agora_whiteboard_allow_participant_editing=True,
            agora_whiteboard_allow_participant_export=False,
        )
        db = SimpleNamespace(scalar=Mock(return_value=ParticipantRole.participant))

        with (
            patch("app.services.agora_products._meeting_settings", return_value=settings_row),
            patch("app.services.agora_products._require_whiteboard", return_value=("app-identifier", "access", "secret")),
        ):
            with self.assertRaises(AgoraIntegrationError) as raised:
                await issue_whiteboard_credentials(meeting, uuid4(), db)

        self.assertEqual(raised.exception.status_code, 403)

    async def test_stopping_whiteboard_sharing_bans_existing_room_and_preserves_uuid(self):
        meeting = SimpleNamespace(id=uuid4())
        settings_row = SimpleNamespace(
            agora_whiteboard_uuid="whiteboard-uuid",
            agora_whiteboard_closed=False,
            agora_whiteboard_shared=True,
            agora_whiteboard_allow_participant_editing=False,
            agora_whiteboard_allow_participant_export=False,
        )
        db = SimpleNamespace(commit=Mock())
        ban_room = AsyncMock()

        with (
            patch("app.services.agora_products._meeting_settings", return_value=settings_row),
            patch("app.services.agora_products._require_whiteboard"),
            patch("app.services.agora_products._set_whiteboard_room_banned", ban_room),
        ):
            result = await set_whiteboard_sharing(meeting, False, db)

        self.assertEqual(result["shared"], False)
        self.assertEqual(settings_row.agora_whiteboard_uuid, "whiteboard-uuid")
        self.assertFalse(settings_row.agora_whiteboard_shared)
        ban_room.assert_awaited_once_with("whiteboard-uuid", True)
        db.commit.assert_called_once()

    async def test_export_permission_is_independent_of_whiteboard_editing(self):
        meeting = SimpleNamespace(id=uuid4())
        settings_row = SimpleNamespace(
            agora_whiteboard_uuid="whiteboard-uuid",
            agora_whiteboard_closed=False,
            agora_whiteboard_shared=True,
            agora_whiteboard_allow_participant_editing=False,
            agora_whiteboard_allow_participant_export=False,
        )
        db = SimpleNamespace(commit=Mock())
        ban_room = AsyncMock()

        with (
            patch("app.services.agora_products._meeting_settings", return_value=settings_row),
            patch("app.services.agora_products._require_whiteboard"),
            patch("app.services.agora_products._set_whiteboard_room_banned", ban_room),
        ):
            result = await set_whiteboard_permissions(
                meeting,
                db,
                allow_export=True,
            )

        self.assertFalse(result["allow_participant_editing"])
        self.assertTrue(result["allow_participant_export"])
        self.assertFalse(settings_row.agora_whiteboard_allow_participant_editing)
        ban_room.assert_not_awaited()
        db.commit.assert_called_once()

    async def test_participant_export_requires_permission_but_host_can_export(self):
        meeting_id = uuid4()
        meeting = SimpleNamespace(status=MeetingStatus.live)
        user = SimpleNamespace(id=uuid4())
        settings_row = SimpleNamespace(
            agora_whiteboard_uuid="whiteboard-uuid",
            agora_whiteboard_closed=False,
            agora_whiteboard_shared=True,
            agora_whiteboard_allow_participant_export=False,
        )
        db = SimpleNamespace(
            scalar=Mock(return_value=ParticipantRole.participant),
            commit=Mock(),
        )

        with (
            patch("app.api.meetings.get_authorized_meeting", return_value=meeting),
            patch("app.api.meetings.get_or_create_settings", return_value=settings_row),
        ):
            db.scalar.return_value = None
            with self.assertRaises(HTTPException) as raised:
                get_whiteboard_export_access(meeting_id, user, db)
            self.assertEqual(raised.exception.status_code, 403)

            db.scalar.return_value = ParticipantRole.participant
            settings_row.agora_whiteboard_allow_participant_export = True
            settings_row.agora_whiteboard_shared = False
            with self.assertRaises(HTTPException) as raised:
                get_whiteboard_export_access(meeting_id, user, db)
            self.assertEqual(raised.exception.status_code, 403)

            settings_row.agora_whiteboard_shared = True
            settings_row.agora_whiteboard_allow_participant_export = False
            with self.assertRaises(HTTPException) as raised:
                get_whiteboard_export_access(meeting_id, user, db)
            self.assertEqual(raised.exception.status_code, 403)

            settings_row.agora_whiteboard_allow_participant_export = True
            self.assertEqual(
                get_whiteboard_export_access(meeting_id, user, db),
                {"allowed": True},
            )

            settings_row.agora_whiteboard_allow_participant_export = False
            db.scalar.return_value = ParticipantRole.co_host
            with self.assertRaises(HTTPException) as raised:
                get_whiteboard_export_access(meeting_id, user, db)
            self.assertEqual(raised.exception.status_code, 403)

            db.scalar.return_value = ParticipantRole.host
            self.assertEqual(
                get_whiteboard_export_access(meeting_id, user, db),
                {"allowed": True},
            )

    def test_whiteboard_token_signature_uses_project_access_keys(self):
        fixed_nonce = UUID("87654321-4321-1234-1234-123456789abc")
        with (
            patch("app.services.agora_products.uuid1", return_value=fixed_nonce),
            patch("app.services.agora_products.time.time", return_value=1700000000),
        ):
            token = _whiteboard_token(
                "NETLESSROOM_",
                "access-key",
                "secret-key",
                60000,
                {"role": "2", "uuid": "room-id"},
            )
        token_data = parse_qs(
            base64.urlsafe_b64decode(token.removeprefix("NETLESSROOM_") + "==").decode()
        )
        content = {
            "ak": "access-key",
            "expireAt": "1700000060000",
            "nonce": str(fixed_nonce),
            "role": "2",
            "uuid": "room-id",
        }
        signature = hmac.new(
            b"secret-key",
            json.dumps(content, separators=(",", ":"), ensure_ascii=False).encode(),
            hashlib.sha256,
        ).hexdigest()
        self.assertEqual(token_data["sig"], [signature])

    async def test_whiteboard_token_route_rejects_non_members(self):
        meeting = SimpleNamespace(status=MeetingStatus.live)
        user = SimpleNamespace(id=uuid4())
        db = SimpleNamespace(scalar=Mock(return_value=None))

        with (
            patch("app.api.meetings.get_authorized_meeting", return_value=meeting),
            patch("app.api.meetings.issue_whiteboard_credentials", new_callable=AsyncMock) as issue_token,
        ):
            with self.assertRaises(HTTPException) as raised:
                await get_whiteboard_token(uuid4(), user, db)

        self.assertEqual(raised.exception.status_code, 403)
        issue_token.assert_not_awaited()

    async def test_ai_start_requires_credentials_before_request(self):
        with patch("app.services.agora_products._require_core_agora"), patch(
            "app.services.agora_products.settings.agora_customer_id", None
        ), patch("app.services.agora_products.settings.agora_customer_secret", None):
            with self.assertRaises(AgoraIntegrationError) as raised:
                from app.services.agora_products import _require_conversational_ai

                _require_conversational_ai()

        self.assertEqual(raised.exception.status_code, 503)


if __name__ == "__main__":
    unittest.main()
