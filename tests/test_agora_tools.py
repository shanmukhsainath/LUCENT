import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

from fastapi import HTTPException

from app.api.meetings import get_whiteboard_token
from app.models import MeetingStatus, ParticipantRole
from app.services.agora_products import (
    AgoraIntegrationError,
    issue_whiteboard_credentials,
    start_conversational_ai,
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

    async def test_whiteboard_issues_a_read_only_token_to_broadcast_viewers(self):
        meeting = SimpleNamespace(id=uuid4(), meeting_type="broadcast")
        user_id = uuid4()
        settings_row = SimpleNamespace(agora_whiteboard_uuid=None, agora_whiteboard_closed=False)
        client = FakeAgoraClient(
            [
                FakeResponse(201, {"uuid": "whiteboard-uuid"}),
                FakeResponse(201, "reader-room-token"),
            ]
        )
        db = SimpleNamespace(scalar=Mock(return_value=ParticipantRole.viewer), commit=Mock())

        with (
            patch("app.services.agora_products._meeting_settings", return_value=settings_row),
            patch("app.services.agora_products._require_whiteboard", return_value=("app-identifier", "access", "secret")),
            patch("app.services.agora_products._whiteboard_sdk_token", new_callable=AsyncMock, return_value="sdk-token"),
            patch("app.services.agora_products.httpx.AsyncClient", return_value=client),
        ):
            credentials = await issue_whiteboard_credentials(meeting, user_id, db)

        self.assertEqual(credentials["room_uuid"], "whiteboard-uuid")
        self.assertEqual(credentials["room_token"], "reader-room-token")
        self.assertEqual(credentials["role"], "reader")
        self.assertNotIn("access", credentials.values())
        self.assertEqual(client.requests[1]["json"], {"lifespan": 3600000, "role": "reader"})
        self.assertEqual(settings_row.agora_whiteboard_uuid, "whiteboard-uuid")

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
