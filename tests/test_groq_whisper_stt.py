"""Offline regression checks for original-language Groq Whisper captions."""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from app.api.websocket import deliver_movie_caption, detected_language
from app.realtime.manager import MeetingConnectionManager
from app.services.whisper_engine import GroqWhisperTranscriber


class GroqWhisperSTTTests(unittest.TestCase):
    def test_supported_languages_are_kept_as_original_language_captions(self):
        previous = {}
        for name, code in (("English", "en"), ("Telugu", "te"), ("Tamil", "ta"),
                           ("Hindi", "hi"), ("Kannada", "kn"), ("Malayalam", "ml")):
            with self.subTest(language=name):
                self.assertEqual(
                    detected_language(SimpleNamespace(language=name, confidence=0.8), uuid4(), previous,
                                      "a sufficiently clear spoken phrase"), code)

    def test_caption_delivery_contains_original_text(self):
        meeting_id, viewer_id = uuid4(), uuid4()
        state = SimpleNamespace(captions_enabled=True)
        send = AsyncMock()
        with patch("app.api.websocket.manager.connected_users", return_value=[viewer_id]), \
             patch("app.api.websocket.manager.get_user_media_state", return_value=state), \
             patch("app.api.websocket.manager.send_to_user", new=send):
            asyncio.run(deliver_movie_caption(meeting_id, {"text": "తెలుగు మాట", "language": "te"}, final=True))
        payload = send.await_args.args[2]["payload"]
        self.assertEqual(payload["text"], "తెలుగు మాట")
        self.assertEqual(payload["original"], "తెలుగు మాట")

    def test_groq_whisper_uses_only_the_transcriptions_endpoint(self):
        transcriber = GroqWhisperTranscriber()
        transcriptions = AsyncMock(return_value=SimpleNamespace(
            text="తెలుగు మాట", language="telugu", segments=[]))
        # Deliberately expose no translations endpoint: any translation call fails.
        transcriber._client = SimpleNamespace(audio=SimpleNamespace(
            transcriptions=SimpleNamespace(create=transcriptions)))
        audio = b"\x01\x00" * 8_000
        with patch("app.services.whisper_engine.settings.groq_api_key", "test-key"), \
             patch("app.services.whisper_engine.settings.groq_whisper_model", "whisper-large-v3"):
            result = asyncio.run(transcriber.transcribe_pcm(audio, language="te"))
        self.assertEqual(result.text, "తెలుగు మాట")
        request = transcriptions.await_args.kwargs
        self.assertEqual(request["model"], "whisper-large-v3")
        self.assertEqual(request["language"], "te")
        self.assertNotIn("task", request)
        self.assertTrue(request["file"][1].startswith(b"RIFF"))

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
        self.assertFalse(hasattr(state, "caption_mode"))


if __name__ == "__main__":
    unittest.main()
