"""Offline checks for local Whisper meeting transcription and captions."""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from app.api.websocket import deliver_movie_caption, detected_language
from app.realtime.manager import MeetingConnectionManager
from app.services.whisper_engine import LocalWhisperTranscriber


class LocalWhisperSTTTests(unittest.TestCase):
    def test_language_detection_accepts_languages_without_an_allowlist(self):
        self.assertEqual(detected_language(SimpleNamespace(language="fr")), "fr")
        self.assertEqual(detected_language(SimpleNamespace(language=None)), "und")

    def test_caption_delivery_contains_original_text(self):
        meeting_id, viewer_id = uuid4(), uuid4()
        state = SimpleNamespace(captions_enabled=True)
        send = AsyncMock()
        with patch("app.api.websocket.manager.connected_users", return_value=[viewer_id]), \
             patch("app.api.websocket.manager.get_user_media_state", return_value=state), \
             patch("app.api.websocket.manager.send_to_user", new=send):
            asyncio.run(deliver_movie_caption(meeting_id, {"text": "Hello there"}, final=True))
        payload = send.await_args.args[2]["payload"]
        self.assertEqual(payload["text"], "Hello there")
        self.assertEqual(payload["original"], "Hello there")

    def test_local_transcriber_uses_configured_model_and_returns_segments(self):
        transcriber = LocalWhisperTranscriber()
        transcriber._model = SimpleNamespace(transcribe=lambda *_args, **_kwargs: (
            [SimpleNamespace(text=" hello", start=0.0, end=0.5, avg_logprob=-0.2)],
            SimpleNamespace(language="fr"),
        ))
        result = asyncio.run(transcriber.transcribe_pcm(b"\x01\x00" * 8_000))
        self.assertEqual(result.text, "hello")
        self.assertEqual(result.language, "fr")

    def test_caption_preference_has_no_language_mode(self):
        class FakeWebSocket:
            async def accept(self, **_kwargs):
                pass

        async def configure():
            manager = MeetingConnectionManager()
            meeting, user = uuid4(), uuid4()
            socket = FakeWebSocket()
            await manager.connect(meeting, user, socket, admitted=True)
            manager.update_caption_preference(socket, True)
            return manager.get_media_state(socket)

        state = asyncio.run(configure())
        self.assertTrue(state.captions_enabled)
        self.assertFalse(hasattr(state, "speech_language"))


if __name__ == "__main__":
    unittest.main()
