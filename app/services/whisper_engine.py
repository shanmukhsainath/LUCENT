"""Local faster-whisper transcription for meeting PCM chunks."""
import asyncio
import io
import logging
import math
import os
import sys
import time
import wave
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from threading import Lock

from app.database.config import settings

logger = logging.getLogger(__name__)
_cuda_dll_directory_handles = []


def prepare_windows_cuda_dll_paths() -> None:
    """Expose NVIDIA pip-wheel DLLs to CTranslate2 on Windows."""
    if os.name != "nt":
        return
    nvidia_root = Path(sys.prefix) / "Lib" / "site-packages" / "nvidia"
    search_paths = []
    current_path = os.environ.get("PATH", "")
    existing_paths = {entry.casefold() for entry in current_path.split(os.pathsep) if entry}
    for component in ("cublas", "cuda_runtime", "cuda_nvrtc"):
        directory = nvidia_root / component / "bin"
        if directory.is_dir():
            directory_text = str(directory)
            if directory_text.casefold() not in existing_paths:
                search_paths.append(directory_text)
            try:
                _cuda_dll_directory_handles.append(os.add_dll_directory(directory_text))
            except OSError:
                logger.warning("Unable to register CUDA DLL directory: %s", directory)
    if search_paths:
        os.environ["PATH"] = os.pathsep.join([*search_paths, current_path])


class WhisperError(RuntimeError):
    pass


@dataclass(frozen=True)
class WhisperResult:
    text: str
    language: str | None = None
    confidence: float | None = None
    start_seconds: float | None = None
    end_seconds: float | None = None


class LocalWhisperTranscriber:
    """Loads the configured model once and runs inference off the event loop."""

    def __init__(self):
        self._model = None
        self._model_lock = Lock()
        self._using_cpu_fallback = False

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

    def _get_model(self):
        if self._model is None:
            with self._model_lock:
                if self._model is None:
                    try:
                        prepare_windows_cuda_dll_paths()
                        from faster_whisper import WhisperModel
                    except ImportError as error:
                        raise WhisperError("Install faster-whisper to enable local speech recognition.") from error
                    try:
                        self._model = WhisperModel(
                            settings.whisper_model,
                            device=settings.whisper_device,
                            compute_type=settings.whisper_compute_type,
                        )
                        logger.info("Loaded local Whisper model %s (%s, %s)", settings.whisper_model,
                                    settings.whisper_device, settings.whisper_compute_type)
                    except Exception as error:
                        # int8_float16 is a CUDA optimization; retain the requested
                        # configuration while making auto-device usable on CPU hosts.
                        if (settings.whisper_device == "auto"
                                and settings.whisper_compute_type == "int8_float16"):
                            try:
                                self._model = WhisperModel(
                                    settings.whisper_model, device="cpu", compute_type="int8"
                                )
                                self._using_cpu_fallback = True
                                logger.info("Local Whisper auto-fell back to CPU int8")
                                return self._model
                            except Exception:
                                pass
                        logger.exception("Unable to load the local Whisper model.")
                        raise WhisperError(f"Unable to load local Whisper model '{settings.whisper_model}'.") from error
        return self._model

    def _get_cpu_fallback_model(self):
        with self._model_lock:
            if not self._using_cpu_fallback:
                from faster_whisper import WhisperModel

                self._model = WhisperModel(
                    settings.whisper_model, device="cpu", compute_type="int8"
                )
                self._using_cpu_fallback = True
                logger.warning("CUDA runtime unavailable; using local Whisper CPU int8 fallback")
            return self._model

    @staticmethod
    def _transcribe_with_model(model, samples, language):
        segments, info = model.transcribe(
            samples,
            language=language,
            task="transcribe",
            beam_size=1,
            vad_filter=False,
            condition_on_previous_text=False,
        )
        return list(segments), info

    def _transcribe_sync(self, audio: bytes, language: str | None) -> WhisperResult:
        import numpy as np

        if not audio or len(audio) % 2:
            raise WhisperError("The meeting audio chunk is empty or malformed.")
        samples = np.frombuffer(audio, dtype=np.int16).astype(np.float32) / 32768.0
        started = time.perf_counter()
        try:
            segments, info = self._transcribe_with_model(self._get_model(), samples, language)
        except Exception as error:
            message = str(error).lower()
            cuda_runtime_missing = any(marker in message for marker in (
                "cublas64_", "cudnn", "cuda driver", "cuda error", "cuda runtime",
            ))
            if settings.whisper_device == "auto" and cuda_runtime_missing:
                try:
                    segments, info = self._transcribe_with_model(
                        self._get_cpu_fallback_model(), samples, language
                    )
                except Exception as fallback_error:
                    logger.exception("Local Whisper CPU fallback failed.")
                    raise WhisperError("Local speech recognition failed on both the automatic device and CPU.") from fallback_error
            else:
                logger.exception("Local Whisper transcription failed.")
                raise WhisperError("Local speech recognition failed while processing this audio.") from error
        text = " ".join(str(segment.text or "").strip() for segment in segments).strip()
        avg_logprob = [float(segment.avg_logprob) for segment in segments if getattr(segment, "avg_logprob", None) is not None]
        confidence = min(1.0, max(0.0, sum(math.exp(value) for value in avg_logprob) / len(avg_logprob))) if avg_logprob else None
        logger.info("Local Whisper STT: latency_ms=%.0f audio_seconds=%.1f model=%s",
                    (time.perf_counter() - started) * 1000, len(audio) / 32_000, settings.whisper_model)
        return WhisperResult(
            text=text,
            language=getattr(info, "language", None),
            confidence=confidence,
            start_seconds=float(segments[0].start) if segments else None,
            end_seconds=float(segments[-1].end) if segments else None,
        )

    async def transcribe_pcm(self, audio: bytes, wav_bytes: bytes | None = None, language: str | None = None) -> WhisperResult:
        # Inference and model initialization can take seconds; never block meeting signaling.
        return await asyncio.to_thread(self._transcribe_sync, audio, language)

    async def warmup(self) -> None:
        """Download/load the configured model during API startup."""
        await asyncio.to_thread(self._get_model)

    async def aclose(self) -> None:
        # faster-whisper/CTranslate2 models do not expose an async close method.
        self._model = None
        self._using_cpu_fallback = False


@lru_cache
def get_whisper_model() -> LocalWhisperTranscriber:
    return LocalWhisperTranscriber()
