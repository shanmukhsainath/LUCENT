import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi import HTTPException

from app.api.meetings import decide_meeting_join_request, join_meeting
from app.models import Meeting, MeetingAccessRequest, MeetingStatus, Participant, ParticipantRole
from app.schemas.meetings import JoinMeetingRequest, MeetingJoinDecisionRequest


class FakeSession:
    def __init__(self, scalar_results):
        self.scalar_results = iter(scalar_results)
        self.added = []
        self.commits = 0

    def scalar(self, _statement):
        return next(self.scalar_results)

    def scalars(self, statement):
        value = self.scalar(statement)
        return SimpleNamespace(all=lambda: [value] if value is not None else [])

    def add(self, instance):
        self.added.append(instance)
        if isinstance(instance, MeetingAccessRequest):
            instance.id = instance.id or uuid4()
            instance.created_at = instance.created_at or datetime.now(timezone.utc)

    def flush(self):
        return None

    def commit(self):
        self.commits += 1


def meeting(*, privacy_mode="private", status=MeetingStatus.scheduled):
    return Meeting(
        id=uuid4(),
        created_by_id=uuid4(),
        title="Planning",
        privacy_mode=privacy_mode,
        status=status,
    )


class MeetingAdmissionTests(unittest.IsolatedAsyncioTestCase):
    async def test_private_meeting_creates_request_without_participant_membership(self):
        room = meeting()
        user = SimpleNamespace(id=uuid4(), name="Alex")
        host_id = uuid4()
        db = FakeSession([room, None, None, host_id])

        with patch("app.api.meetings.manager.send_to_user", new_callable=AsyncMock) as send_to_host:
            response = await join_meeting(
                room.id,
                JoinMeetingRequest(role=ParticipantRole.host),
                user,
                db,
            )

        self.assertEqual(response.status, "pending")
        self.assertFalse(any(isinstance(row, Participant) for row in db.added))
        request = next(row for row in db.added if isinstance(row, MeetingAccessRequest))
        send_to_host.assert_awaited_once()
        self.assertEqual(send_to_host.await_args.args[:2], (room.id, host_id))
        self.assertEqual(send_to_host.await_args.args[2]["payload"]["request_id"], str(request.id))

    async def test_public_meeting_admits_new_user_directly(self):
        room = meeting(privacy_mode="public")
        user = SimpleNamespace(id=uuid4(), name="Alex")
        db = FakeSession([room, None])

        response = await join_meeting(
            room.id,
            JoinMeetingRequest(role=ParticipantRole.host),
            user,
            db,
        )

        self.assertEqual(response.status, "admitted")
        participant = next(row for row in db.added if isinstance(row, Participant))
        self.assertEqual(participant.role, ParticipantRole.participant)

    async def test_host_revocation_requires_fresh_approval(self):
        room = meeting()
        user = SimpleNamespace(id=uuid4(), name="Alex")
        revoked = Participant(
            meeting_id=room.id,
            user_id=user.id,
            access_revoked=True,
        )
        db = FakeSession([room, revoked, None, room.created_by_id])

        with patch("app.api.meetings.manager.send_to_user", new_callable=AsyncMock):
            response = await join_meeting(room.id, JoinMeetingRequest(), user, db)

        self.assertEqual(response.status, "pending")
        self.assertTrue(revoked.access_revoked)

    async def test_unknown_privacy_mode_requires_host_approval(self):
        room = meeting(privacy_mode="unlisted")
        user = SimpleNamespace(id=uuid4(), name="Alex")
        db = FakeSession([room, None, None, room.created_by_id])

        with patch("app.api.meetings.manager.send_to_user", new_callable=AsyncMock):
            response = await join_meeting(room.id, JoinMeetingRequest(), user, db)

        self.assertEqual(response.status, "pending")

    async def test_host_approval_creates_participant_membership(self):
        room = meeting()
        requester = SimpleNamespace(id=uuid4(), name="Alex")
        request = MeetingAccessRequest(
            id=uuid4(),
            meeting_id=room.id,
            requester_id=requester.id,
            requester=requester,
            status="pending",
            created_at=datetime.now(timezone.utc),
        )
        db = FakeSession([request, None])
        host = SimpleNamespace(id=room.created_by_id, name="Host")

        with patch("app.api.meetings.get_host_meeting", return_value=room):
            response = decide_meeting_join_request(
                room.id,
                request.id,
                MeetingJoinDecisionRequest(decision="approve"),
                host,
                db,
            )

        self.assertEqual(request.status, "approved")
        self.assertEqual(response.user_id, requester.id)
        admitted = next(row for row in db.added if isinstance(row, Participant))
        self.assertEqual(admitted.user_id, requester.id)
        self.assertFalse(admitted.access_revoked)

    async def test_completed_meeting_rejects_join(self):
        room = meeting(status=MeetingStatus.completed)
        db = FakeSession([room])
        user = SimpleNamespace(id=uuid4(), name="Alex")

        with self.assertRaises(HTTPException) as raised:
            await join_meeting(room.id, JoinMeetingRequest(), user, db)

        self.assertEqual(raised.exception.status_code, 409)
