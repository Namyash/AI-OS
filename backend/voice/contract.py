"""Push-to-talk voice interface contract with zero audio retention (M6.4)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol

VoiceState = Literal["idle", "listening", "transcribing", "speaking"]


class SpeechToText(Protocol):
    """Local STT adapter (whisper.cpp on Linux)."""

    def transcribe(self, pcm_bytes: bytes) -> str: ...


class TextToSpeech(Protocol):
    """Local TTS adapter (Piper on Linux)."""

    def synthesize(self, text: str) -> bytes: ...


@dataclass(slots=True)
class VoiceSession:
    """Tracks push-to-talk state and explicitly wipes in-memory audio right after transcription."""

    stt: SpeechToText
    tts: TextToSpeech
    state: VoiceState = "idle"
    _buffer: bytearray | None = None

    def start_listening(self) -> None:
        self._wipe_buffer()
        self._buffer = bytearray()
        self.state = "listening"

    def feed_audio(self, chunk: bytes) -> None:
        if self.state != "listening" or self._buffer is None:
            raise RuntimeError("Voice session is not listening.")
        self._buffer.extend(chunk)

    def stop_and_transcribe(self) -> str:
        if self.state != "listening" or self._buffer is None:
            raise RuntimeError("Voice session is not listening.")
        self.state = "transcribing"
        try:
            payload = bytes(self._buffer)
            return self.stt.transcribe(payload).strip()
        finally:
            self._wipe_buffer()
            self.state = "idle"

    def speak(self, text: str) -> bytes:
        self.state = "speaking"
        try:
            return self.tts.synthesize(text)
        finally:
            self.state = "idle"

    def cancel(self) -> None:
        self._wipe_buffer()
        self.state = "idle"

    @property
    def has_retained_audio(self) -> bool:
        return self._buffer is not None and len(self._buffer) > 0

    def _wipe_buffer(self) -> None:
        if self._buffer is not None:
            for idx in range(len(self._buffer)):
                self._buffer[idx] = 0
            self._buffer.clear()
            self._buffer = None
