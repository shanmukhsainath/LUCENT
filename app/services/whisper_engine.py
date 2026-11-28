"""Async Groq Whisper large-v3 transcription for meeting PCM chunks."""
import io
import logging
import math
import time
import wave
from collections import deque
from dataclasses import dataclass
from functools import lru_cache
from threading import Lock

from app.database.config import settings

logger = logging.getLogger(__name__)


class WhisperError(RuntimeError):
    pass


@dataclass(frozen=True)
class WhisperResult:
    text: str
    language: str | None = None
    confidence: float | None = None
    start_seconds: float | None = None
    end_seconds: float | None = None


class GroqWhisperTranscriber:
    def __init__(self):
        self._client = None
        self._client_lock = Lock()
        self._stt_samples = deque(maxlen=200)
        self._request_count = 0
        self._request_attempts = 0
        self._audio_seconds = 0.0
        self._estimated_billed_seconds = 0.0

    def _get_client(self):
        if self._client is None:
            with self._client_lock:
                if self._client is None:
                    try:
                        from groq import AsyncGroq
                        self._client = AsyncGroq(
                            api_key=settings.groq_api_key,
                            timeout=settings.llm_timeout_seconds,
                            max_retries=0,
                        )
                    except ImportError as error:
                        raise WhisperError("The Groq Python SDK is missing on the API server.") from error
        return self._client

    async def aclose(self) -> None:
        client, self._client = self._client, None
        if client is not None:
            await client.close()

    @staticmethod
    def encode_pcm_wav(audio: bytes) -> bytes:
        if not audio or len(audio) % 2:
            raise WhisperError("The meeting audio chunk is empty or malformed.")
        wav_buffer = io.BytesIO()
        with wave.open(wav_buffer, "wb") as wav_file:
            wav_file.setnchannels(1)
            wav_file.setsampwidth(2)
            wav_file.setframerate(16_000)
            wav_file.writeframes(audio)
        return wav_buffer.getvalue()

    def _record_request(self, elapsed: float, audio: bytes) -> None:
        self._stt_samples.append(elapsed)
        self._request_count += 1
        audio_seconds = len(audio) / (16_000 * 2)
        self._audio_seconds += audio_seconds
        self._request_attempts += 1
        self._estimated_billed_seconds += max(10.0, audio_seconds)
        average_ms = (sum(self._stt_samples) / len(self._stt_samples)) * 1000
        requests_per_audio_minute = self._request_attempts / max(self._audio_seconds / 60, 1 / 60)
        logger.info(
            "Groq Whisper STT metrics: latency_ms=%.0f average_latency_ms=%.0f "
            "requests=%d request_attempts=%d requests_per_audio_minute=%.1f audio_seconds_total=%.1f "
            "estimated_billed_audio_seconds=%.1f audio_bytes=%d",
            elapsed * 1000, average_ms, self._request_count, self._request_attempts,
            requests_per_audio_minute, self._audio_seconds, self._estimated_billed_seconds, len(audio),
        )

    async def transcribe_pcm(self, audio: bytes, wav_bytes: bytes | None = None, language: str | None = None) -> WhisperResult:
        if not settings.groq_api_key:
            raise WhisperError("Groq speech recognition is not configured on the API server.")
        wav_bytes = wav_bytes or self.encode_pcm_wav(audio)
        started = time.perf_counter()
        try:
            return await self._transcribe_with_groq(audio, wav_bytes, language)
        finally:
            self._record_request(time.perf_counter() - started, audio)

    async def _transcribe_with_groq(self, audio: bytes, wav_bytes: bytes, language: str | None = None) -> WhisperResult:
        try:
            request = dict(
                file=("meeting-audio.wav", wav_bytes),
                model=settings.groq_whisper_model,
                response_format="verbose_json",
                temperature=0,
            )
            if language:
                request["language"] = language
            result = await self._get_client().audio.transcriptions.create(**request)
            text = str(getattr(result, "text", "") or "").strip()
            segments = getattr(result, "segments", None) or []
            confidence_values = [
                math.exp(float(getattr(segment, "avg_logprob", -10.0)))
                for segment in segments
                if getattr(segment, "avg_logprob", None) is not None
            ]
            confidence = min(1.0, max(0.0, sum(confidence_values) / len(confidence_values))) if confidence_values else None
            return WhisperResult(
                text=text,
                language=getattr(result, "language", None),
                confidence=confidence,
                start_seconds=float(getattr(segments[0], "start", 0.0)) if segments else None,
                end_seconds=float(getattr(segments[-1], "end", 0.0)) if segments else None,
            )
        except WhisperError:
            raise
        except Exception as error:
            logger.exception("Groq Whisper transcription failed.")
            status_code = getattr(error, "status_code", None)
            if status_code == 401:
                message = "Groq speech recognition rejected the server API key. Check GROQ_API_KEY."
            elif status_code == 429:
                message = "Groq speech recognition is rate limited. Try again shortly."
            elif status_code in {400, 413, 422}:
                message = "Groq could not process this audio segment. Try speaking a little longer."
            else:
                message = "Groq speech recognition is temporarily unavailable."
            raise WhisperError(message) from error

@lru_cache
def get_whisper_model() -> GroqWhisperTranscriber:
    return GroqWhisperTranscriber()
