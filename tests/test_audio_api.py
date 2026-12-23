"""Network-independent tests of the Hermes audio transport and WAV framing."""

import asyncio
import base64
import io
import json
import unittest
from contextlib import asynccontextmanager
import wave

from custom_components.hermes_conversation.audio_api import (
    HermesAudioAuthError,
    HermesAudioClient,
    HermesAudioError,
    MAX_PCM_BYTES,
    pcm_to_wav,
)


class Response:
    def __init__(self, status, payload):
        self.status = status
        self.payload = json.dumps(payload).encode()
        self.content = self

    async def iter_chunked(self, size):
        for start in range(0, len(self.payload), size):
            yield self.payload[start:start + size]


class Session:
    def __init__(self, *responses):
        self.responses = iter(responses)
        self.calls = []

    @asynccontextmanager
    async def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        response = next(self.responses)
        if isinstance(response, Exception):
            raise response
        yield response


def missing(field):
    return Response(422, {"detail": [{"type": "missing", "loc": ["body", field]}]})


class TestHermesAudioAPI(unittest.IsolatedAsyncioTestCase):
    def make_client(self, *responses):
        session = Session(*responses)
        return HermesAudioClient(session, "http://hermes.local:30433/", "test-token"), session

    def test_wav_header_and_payload(self):
        raw = b"\x00\x01\x02\x03"
        with wave.open(io.BytesIO(pcm_to_wav(raw)), "rb") as wav:
            self.assertEqual((wav.getnchannels(), wav.getsampwidth(), wav.getframerate()), (1, 2, 16000))
            self.assertEqual(wav.readframes(wav.getnframes()), raw)

    def test_reject_invalid_pcm(self):
        for raw in (b"", b"\x00", b"\0" * (MAX_PCM_BYTES + 2)):
            with self.subTest(length=len(raw)), self.assertRaises(HermesAudioError):
                pcm_to_wav(raw)

    def test_reject_unsafe_base_urls(self):
        for url in ("file:///x", "http://secret@hermes.local", "http://hermes.local?token=abc", "https://hermes.local/#x"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                HermesAudioClient(Session(), url, "test-token")

    async def test_validation_is_non_billable_and_authenticated(self):
        client, session = self.make_client(missing("data_url"), missing("text"))
        await client.async_validate()
        self.assertEqual([url for url, _ in session.calls], [
            "http://hermes.local:30433/api/audio/transcribe",
            "http://hermes.local:30433/api/audio/speak",
        ])
        for _, kwargs in session.calls:
            self.assertEqual(kwargs["json"], {})
            self.assertEqual(kwargs["headers"], {"X-Hermes-Session-Token": "test-token"})
            self.assertFalse(kwargs["allow_redirects"])

    async def test_validation_rejects_unexpected_422(self):
        client, _ = self.make_client(missing("unrelated"))
        with self.assertRaises(HermesAudioError):
            await client.async_validate()

    async def test_transcribe(self):
        client, session = self.make_client(Response(200, {"ok": True, "transcript": " Γεια σου "}))
        self.assertEqual(await client.async_transcribe(b"\x00\x01"), "Γεια σου")
        payload = session.calls[0][1]["json"]
        self.assertEqual(payload["mime_type"], "audio/wav")
        audio = base64.b64decode(payload["data_url"].split(",", 1)[1])
        with wave.open(io.BytesIO(audio), "rb") as wav:
            self.assertEqual(wav.readframes(1), b"\x00\x01")

    async def test_silence_result(self):
        client, _ = self.make_client(Response(200, {"ok": True, "transcript": ""}))
        self.assertEqual(await client.async_transcribe(b"\x00\x00"), "")

    async def test_synthesis(self):
        audio = b"fake-mp3"
        client, session = self.make_client(Response(200, {
            "ok": True, "mime_type": "audio/mpeg",
            "data_url": "data:audio/mpeg;base64," + base64.b64encode(audio).decode(),
        }))
        self.assertEqual(await client.async_synthesize("Hello"), ("mp3", audio))
        self.assertEqual(session.calls[0][1]["json"], {"text": "Hello"})

    async def test_synthesis_rejects_invalid_format_or_encoding(self):
        for mime, data_url in [
            ("text/html", "data:text/html;base64,YQ=="),
            ("audio/mpeg", "data:audio/wav;base64,YQ=="),
            ("audio/mpeg", "data:audio/mpeg;base64,!!!"),
            ("audio/mpeg", "data:audio/mpeg;base64,"),
        ]:
            with self.subTest(mime=mime, data_url=data_url):
                client, _ = self.make_client(Response(200, {
                    "ok": True, "mime_type": mime, "data_url": data_url,
                }))
                with self.assertRaises(HermesAudioError):
                    await client.async_synthesize("Hello")

    async def test_auth_failure_does_not_expose_provider_payload(self):
        client, _ = self.make_client(Response(401, {"detail": "sensitive"}))
        with self.assertRaises(HermesAudioAuthError) as caught:
            await client.async_transcribe(b"\0\0")
        self.assertNotIn("sensitive", str(caught.exception))

    async def test_transport_timeout_and_redirect(self):
        for response in (asyncio.TimeoutError(), Response(302, {"detail": "redirect"})):
            with self.subTest(response=response):
                client, _ = self.make_client(response)
                with self.assertRaises(HermesAudioError):
                    await client.async_transcribe(b"\0\0")
