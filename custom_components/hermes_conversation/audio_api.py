"""Client for the authenticated Hermes web application's audio endpoints."""

from __future__ import annotations

import asyncio
import base64
import binascii
import io
import json
from urllib.parse import urlsplit
import wave

import aiohttp

# Half-duplex Assist commands are bounded to two minutes of 16 kHz mono PCM.
MAX_PCM_BYTES = 16000 * 2 * 120
MAX_RESPONSE_BYTES = 16 * 1024 * 1024
AUDIO_TIMEOUT = 120
AUDIO_LANGUAGES = ("en", "el")
_AUDIO_EXTENSIONS = {
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/wav": "wav",
    "audio/wave": "wav",
    "audio/x-wav": "wav",
    "audio/ogg": "ogg",
    "audio/flac": "flac",
    "audio/aac": "aac",
    "audio/mp4": "m4a",
    "audio/x-m4a": "m4a",
}


class HermesAudioError(Exception):
    """Audio transport, provider or protocol failure (no sensitive payloads)."""


class HermesAudioAuthError(HermesAudioError):
    """Hermes refused the dashboard session token."""


def normalize_audio_url(url: str) -> str:
    """Accept an HTTP(S) base URL, never embedded credentials or query tokens."""
    url = url.strip().rstrip("/")
    try:
        parts = urlsplit(url)
        # Accessing port also rejects malformed or out-of-range ports.
        _ = parts.port
    except ValueError:
        raise ValueError("Invalid Hermes web API URL") from None
    if (
        parts.scheme not in ("http", "https")
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or parts.query
        or parts.fragment
        or any(c.isspace() for c in url)
    ):
        raise ValueError("Invalid Hermes web API URL")
    return url


def pcm_to_wav(pcm: bytes) -> bytes:
    """Wrap raw 16-bit, 16 kHz mono PCM from Assist in a WAV container."""
    if not pcm or len(pcm) % 2 or len(pcm) > MAX_PCM_BYTES:
        raise HermesAudioError("Invalid or oversized PCM recording")
    with io.BytesIO() as buffer:
        with wave.open(buffer, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(16000)
            wav.writeframes(pcm)
        return buffer.getvalue()


class HermesAudioClient:
    """Reuse the default Hermes profile's configured STT and TTS providers."""

    def __init__(
        self, session: aiohttp.ClientSession, url: str, token: str
    ) -> None:
        self._session = session
        self._base = normalize_audio_url(url)
        if not token or any(c.isspace() for c in token):
            raise ValueError("Invalid Hermes session token")
        self._token = token

    async def _post(
        self, path: str, payload: dict, *, validate: bool = False
    ) -> dict:
        """Bound responses, refuse redirects, and never leak provider error bodies."""
        try:
            async with self._session.post(
                f"{self._base}{path}",
                json=payload,
                headers={"X-Hermes-Session-Token": self._token},
                timeout=aiohttp.ClientTimeout(total=10 if validate else AUDIO_TIMEOUT),
                allow_redirects=False,
            ) as response:
                if response.status in (401, 403):
                    raise HermesAudioAuthError("Hermes audio authentication failed")
                # An intentionally empty request checks these routes without
                # invoking transcription or synthesis (and incurring costs).
                if validate and response.status not in (400, 422):
                    raise HermesAudioError("Hermes audio endpoint validation failed")
                if not validate and response.status != 200:
                    raise HermesAudioError(f"Hermes audio request failed (HTTP {response.status})")
                body = bytearray()
                limit = 64 * 1024 if validate else MAX_RESPONSE_BYTES
                async for chunk in response.content.iter_chunked(65536):
                    if len(body) + len(chunk) > limit:
                        raise HermesAudioError("Hermes audio response is too large")
                    body.extend(chunk)
                result = json.loads(body)
                if not isinstance(result, dict):
                    raise HermesAudioError("Invalid Hermes audio response")
                if validate:
                    field = "data_url" if path.endswith("/transcribe") else "text"
                    detail = result.get("detail")
                    expected_text = (
                        "Invalid audio payload" if field == "data_url" else "Text is required"
                    )
                    missing = isinstance(detail, list) and any(
                        isinstance(item, dict)
                        and item.get("type") == "missing"
                        and item.get("loc") == ["body", field]
                        for item in detail
                    )
                    if not missing and detail != expected_text:
                        raise HermesAudioError("Unexpected audio validation response")
                elif result.get("ok") is not True:
                    raise HermesAudioError("Hermes audio provider failed")
                return result
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, UnicodeError):
            raise HermesAudioError("Could not read Hermes audio response") from None

    async def async_validate(self) -> None:
        """Verify both authenticated audio routes without processing audio."""
        await self._post("/api/audio/transcribe", {}, validate=True)
        await self._post("/api/audio/speak", {}, validate=True)

    async def async_transcribe(self, pcm: bytes) -> str:
        """Send a completed recording and return the transcript."""
        wav = pcm_to_wav(pcm)
        data = await self._post(
            "/api/audio/transcribe",
            {
                "data_url": "data:audio/wav;base64," + base64.b64encode(wav).decode("ascii"),
                "mime_type": "audio/wav",
            },
        )
        transcript = data.get("transcript")
        if not isinstance(transcript, str):
            raise HermesAudioError("Hermes returned an invalid transcript")
        return transcript.strip()

    async def async_synthesize(self, message: str) -> tuple[str, bytes]:
        """Get a complete synthesized audio file from Hermes."""
        if not message.strip():
            raise HermesAudioError("Cannot synthesize empty text")
        data = await self._post("/api/audio/speak", {"text": message})
        data_url = data.get("data_url")
        mime_type = data.get("mime_type")
        if not isinstance(data_url, str) or not isinstance(mime_type, str):
            raise HermesAudioError("Hermes returned invalid audio metadata")
        mime = mime_type.split(";", 1)[0].strip().lower()
        extension = _AUDIO_EXTENSIONS.get(mime)
        prefix = f"data:{mime_type};base64,"
        if not extension or not data_url.startswith(prefix):
            raise HermesAudioError("Unsupported Hermes audio format")
        try:
            audio = base64.b64decode(data_url[len(prefix):], validate=True)
        except (ValueError, binascii.Error):
            raise HermesAudioError("Hermes returned invalid base64 audio") from None
        if not audio:
            raise HermesAudioError("Hermes returned empty audio")
        return extension, audio
