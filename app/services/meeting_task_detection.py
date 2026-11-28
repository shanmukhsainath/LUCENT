"""Bounded background task extraction for completed, authorized meeting transcripts."""
import asyncio
import json
import logging
import re
from datetime import datetime, time, timezone
from difflib import SequenceMatcher
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select, update

from app.database.config import settings
from app.database.session import SessionLocal
from app.models import MEETING_CONTROLLER_ROLES, Meeting, MeetingSettings, Participant, Task, Transcript, User
from app.realtime.manager import manager

logger = logging.getLogger(__name__)
MAX_TASK_JOBS = 512
CONFIRMATION_THRESHOLD = 0.82
MIN_TASK_CONFIDENCE = 0.60
_jobs: asyncio.Queue[UUID] = asyncio.Queue(maxsize=MAX_TASK_JOBS)
_worker: asyncio.Task | None = None

TASK_SCHEMA = {
    "type": "json_schema",
    "json_schema": {
        "name": "meeting_action_items",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "tasks": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string"},
                            "description": {"type": "string"},
                            "assigned_to": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                            "deadline": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                            "priority": {"type": "string", "enum": ["low", "medium", "high", "urgent"]},
                            "confidence": {"type": "number"},
                            "source_transcript": {"type": "string"},
                        },
                        "required": ["title", "description", "assigned_to", "deadline", "priority", "confidence", "source_transcript"],
                        "additionalProperties": False,
                    },
                }
            },
            "required": ["tasks"],
            "additionalProperties": False,
        },
    },
}

TASK_SYSTEM_PROMPT = """Extract only real, actionable commitments from this single completed meeting transcript segment.
Do not create tasks from conversation, questions, suggestions, jokes, hypothetical examples, or conditional possibilities.
Never invent a person or deadline. assigned_to must be a name explicitly addressed in this segment, otherwise null.
Resolve relative dates from the provided meeting time and timezone, output YYYY-MM-DD, or null if not sufficiently clear.
Use a concise imperative task title; preserve useful context in description. Quote the source text exactly.
Return an empty tasks array if no clear action is committed. Confidence must reflect evidence, from 0.0 to 1.0."""
TASK_INTENT_CUE = re.compile(
    r"\b(?:please|action item|follow[- ]?up|assigned? to|responsible for|owner is|"
    r"need(?:s)? to|must|will (?:do|send|share|finish|complete|prepare|deliver|review|fix|build|update|call|schedule)|"
    r"i(?:'|’)ll (?:do|send|share|finish|complete|prepare|deliver|review|fix|build|update|call|schedule)|"
    r"by (?:tomorrow|today|monday|tuesday|wednesday|thursday|friday|saturday|sunday|next week|\d{1,2}(?:st|nd|rd|th)?)|"
    r"before (?:the next|our next|tomorrow|friday)|deadline|take care of|make sure to|can you (?:send|share|finish|complete|prepare|review|fix|build|update))\b",
    re.IGNORECASE,
)


def enqueue_task_detection(transcript_id: UUID) -> bool:
    try:
        _jobs.put_nowait(transcript_id)
        return True
    except asyncio.QueueFull:
        logger.error("Task detection queue is full; transcript_id=%s remains unprocessed.", transcript_id)
        return False


async def start_task_detection_worker() -> None:
    global _worker
    if _worker is None or _worker.done():
        _worker = asyncio.create_task(_run_worker(), name="meetmind-task-detection")


async def stop_task_detection_worker() -> None:
    global _worker
    if _worker is not None:
        _worker.cancel()
        await asyncio.gather(_worker, return_exceptions=True)
        _worker = None


async def _run_worker() -> None:
    while True:
        transcript_id = await _jobs.get()
        try:
            await _process_with_retries(transcript_id)
        finally:
            _jobs.task_done()


async def _process_with_retries(transcript_id: UUID) -> None:
    for attempt in range(3):
        try:
            await _process_transcript(transcript_id)
            return
        except Exception:
            logger.exception("Automatic task extraction failed (attempt %s); transcript_id=%s", attempt + 1, transcript_id)
            if attempt < 2:
                db = SessionLocal()
                try:
                    db.execute(update(Transcript).where(
                        Transcript.id == transcript_id,
                        Transcript.task_detection_status == "processing",
                    ).values(task_detection_status="pending"))
                    db.commit()
                finally:
                    db.close()
                await asyncio.sleep(2 ** attempt)
    db = SessionLocal()
    try:
        db.execute(update(Transcript).where(Transcript.id == transcript_id,
                   Transcript.task_detection_status == "processing").values(task_detection_status="failed"))
        db.commit()
    finally:
        db.close()


async def _extract_candidates(transcript: Transcript, speaker: User, meeting: Meeting, participant_names: list[str]) -> list[dict]:
    if not settings.groq_api_key:
        raise RuntimeError("Task detection requires GROQ_API_KEY on the API server.")
    try:
        from groq import AsyncGroq
    except ImportError as error:
        raise RuntimeError("Install the Groq Python SDK to enable automatic task detection.") from error

    reference_time = meeting.started_at or meeting.start_time or transcript.created_at or datetime.now(timezone.utc)
    tz_name = "UTC"
    db = SessionLocal()
    try:
        host = db.get(User, meeting.created_by_id)
        if host and host.timezone:
            tz_name = host.timezone
    finally:
        db.close()
    try:
        reference_time = reference_time.astimezone(ZoneInfo(tz_name))
    except (ZoneInfoNotFoundError, ValueError):
        tz_name = "UTC"
        reference_time = reference_time.astimezone(timezone.utc)

    context = {
        "meeting_time": reference_time.isoformat(),
        "meeting_timezone": tz_name,
        "speaker": speaker.display_name or speaker.name,
        "eligible_assignees": participant_names,
        "transcript": transcript.content,
    }
    async with AsyncGroq(api_key=settings.groq_api_key, timeout=settings.llm_timeout_seconds, max_retries=0) as client:
        response = await client.chat.completions.create(
            model=settings.task_extraction_model,
            messages=[{"role": "system", "content": TASK_SYSTEM_PROMPT},
                      {"role": "user", "content": json.dumps(context, ensure_ascii=False)}],
            response_format=TASK_SCHEMA,
            temperature=0,
        )
    content = response.choices[0].message.content
    if not isinstance(content, str) or not content.strip():
        raise RuntimeError("Task model returned an empty response.")
    result = json.loads(content)
    if not isinstance(result, dict) or not isinstance(result.get("tasks"), list):
        raise ValueError("Task model returned an invalid task list.")
    return result["tasks"]


def _normalized_title(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.casefold()).strip()


def _resolve_deadline(value: str | None, timezone_name: str) -> datetime | None:
    if not value:
        return None
    try:
        day = datetime.strptime(value, "%Y-%m-%d").date()
        return datetime.combine(day, time.max, tzinfo=ZoneInfo(timezone_name))
    except (ValueError, ZoneInfoNotFoundError):
        return None


async def _process_transcript(transcript_id: UUID) -> None:
    db = SessionLocal()
    try:
        claimed = db.execute(update(Transcript).where(
            Transcript.id == transcript_id, Transcript.task_detection_status == "pending"
        ).values(task_detection_status="processing"))
        db.commit()
        if claimed.rowcount != 1:
            return

        transcript = db.get(Transcript, transcript_id)
        if transcript is None:
            return
        meeting = db.get(Meeting, transcript.meeting_id)
        speaker = db.get(User, transcript.speaker_id) if transcript.speaker_id else None
        settings_row = db.scalar(select(MeetingSettings).where(MeetingSettings.meeting_id == transcript.meeting_id))
        role = db.scalar(select(Participant.role).where(
            Participant.meeting_id == transcript.meeting_id,
            Participant.user_id == transcript.speaker_id,
            Participant.left_at.is_(None),
        )) if transcript.speaker_id else None
        if (not meeting or not speaker or not settings_row or not settings_row.auto_task_detection
                or role not in MEETING_CONTROLLER_ROLES):
            transcript.task_detection_status = "processed"
            db.commit()
            return

        eligible = db.execute(select(User.id, User.name, User.display_name).join(
            Participant, Participant.user_id == User.id
        ).where(Participant.meeting_id == meeting.id, Participant.left_at.is_(None))).all()
        participant_names = [name for row in eligible for name in (row.display_name, row.name) if name]
        if not TASK_INTENT_CUE.search(transcript.content):
            transcript.task_detection_status = "processed"
            db.commit()
            return
        candidates = await _extract_candidates(transcript, speaker, meeting, participant_names)
        name_to_id = {}
        for user_id, name, display_name in eligible:
            for label in (name, display_name):
                if label:
                    name_to_id[label.strip().casefold()] = user_id
        host = db.get(User, meeting.created_by_id)
        timezone_name = host.timezone if host and host.timezone else "UTC"
        existing = db.scalars(select(Task).where(
            Task.meeting_id == meeting.id,
            Task.ai_detected.is_(True),
        ).order_by(Task.created_at.desc()).limit(250)).all()
        created = []
        updated = []
        for item in candidates[:8]:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title", "")).strip()[:255]
            source_text = str(item.get("source_transcript", "")).strip()[:4000]
            try:
                confidence = float(item.get("confidence", 0))
            except (ValueError, TypeError):
                continue
            if not title or not source_text or confidence < MIN_TASK_CONFIDENCE:
                continue
            normalized = _normalized_title(title)
            duplicate = next((task for task in existing
                              if SequenceMatcher(None, normalized, _normalized_title(task.title)).ratio() >= 0.88), None)
            deadline = _resolve_deadline(item.get("deadline"), timezone_name)
            if duplicate:
                changed = False
                if deadline and duplicate.due_at != deadline:
                    duplicate.due_at = deadline
                    changed = True
                description = str(item.get("description", "")).strip()
                if description and description.casefold() not in (duplicate.description or "").casefold():
                    duplicate.description = ((duplicate.description or "") + "\n" + description).strip()[:5000]
                    changed = True
                if changed:
                    updated.append(duplicate)
                continue
            assignee = name_to_id.get(str(item.get("assigned_to") or "").strip().casefold())
            priority = item.get("priority") if item.get("priority") in {"low", "medium", "high", "urgent"} else "medium"
            task = Task(
                meeting_id=meeting.id,
                assignee_id=assignee,
                title=title,
                description=str(item.get("description", "")).strip()[:5000] or source_text,
                priority=priority,
                due_at=deadline,
                source_transcript_id=transcript.id,
                created_by_id=speaker.id,
                ai_detected=True,
                ai_confidence=max(0.0, min(1.0, confidence)),
                needs_confirmation=confidence < CONFIRMATION_THRESHOLD,
            )
            db.add(task)
            db.flush()
            existing.append(task)
            created.append(task)
        transcript.task_detection_status = "processed"
        db.commit()
        for task in [*created, *updated]:
            role_targets = manager.connected_users(meeting.id)
            if task.needs_confirmation:
                role_targets = [user_id for user_id in role_targets if db.scalar(select(Participant.role).where(
                    Participant.meeting_id == meeting.id, Participant.user_id == user_id, Participant.left_at.is_(None)
                )) in MEETING_CONTROLLER_ROLES]
            assignee_user = db.get(User, task.assignee_id) if task.assignee_id else None
            payload = {"task_id": str(task.id), "title": task.title, "assignee_id": str(task.assignee_id) if task.assignee_id else None,
                       "assignee_name": (assignee_user.display_name or assignee_user.name) if assignee_user else None,
                       "due_at": task.due_at.isoformat() if task.due_at else None,
                       "speaker_name": speaker.display_name or speaker.name,
                       "needs_confirmation": task.needs_confirmation}
            if task in created:
                for user_id in role_targets:
                    await manager.send_to_user(meeting.id, user_id, {"type": "TASK_DETECTED", "payload": payload})
            await manager.broadcast(meeting.id, {"type": "TASK_UPDATED", "payload": {"task_id": str(task.id)}})
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
