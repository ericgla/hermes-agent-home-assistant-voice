"""Minimal client for the Hermes Agent API server (OpenAI Responses API)."""

from __future__ import annotations

import asyncio
import codecs
from collections.abc import AsyncIterator
from dataclasses import dataclass
import json
import logging
import time
from typing import Any

import aiohttp

_LOGGER = logging.getLogger(__name__)


class HermesError(Exception):
    """Base error talking to Hermes."""


class HermesAuthError(HermesError):
    """The API key was rejected."""


class HermesConnectionError(HermesError):
    """Hermes could not be reached or timed out."""


@dataclass(frozen=True, slots=True)
class TextDelta:
    """A piece of the assistant's reply, as Hermes writes it."""

    text: str


class HermesClient:
    """Talks to a Hermes Agent gateway's API server."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        url: str,
        api_key: str,
    ) -> None:
        self._session = session
        self._base = url.rstrip("/")
        if self._base.endswith("/v1"):
            self._base = self._base[: -len("/v1")]
        self._api_key = api_key

    def _headers(self, session_key: str | None = None) -> dict[str, str]:
        headers = {"Authorization": f"Bearer {self._api_key}"}
        if session_key:
            headers["X-Hermes-Session-Key"] = session_key
        return headers

    async def async_validate(self) -> None:
        """Check reachability and the API key via GET /v1/models."""
        try:
            async with self._session.get(
                f"{self._base}/v1/models",
                headers=self._headers(),
                timeout=aiohttp.ClientTimeout(total=10),
            ) as resp:
                if resp.status in (401, 403):
                    raise HermesAuthError("Invalid API_SERVER_KEY")
                resp.raise_for_status()
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise HermesConnectionError(str(err)) from err

    async def async_health(self) -> dict[str, Any]:
        """Return the gateway's health report.

        GET /health/detailed needs the API key and has readiness checks and
        platform states; gateways without it only have the public GET /health.
        """
        data = await self._async_get_json("/health/detailed")
        if data is None:
            data = await self._async_get_json("/health")
        if not isinstance(data, dict):
            raise HermesError("Health check returned no report")
        return data

    async def _async_get_json(self, path: str) -> Any:
        """GET a JSON endpoint, or None if the gateway doesn't have it."""
        try:
            async with self._session.get(
                f"{self._base}{path}",
                headers=self._headers(),
                timeout=aiohttp.ClientTimeout(total=10),
            ) as resp:
                if resp.status in (401, 403):
                    raise HermesAuthError("Invalid API_SERVER_KEY")
                if resp.status == 404:
                    return None
                resp.raise_for_status()
                return await resp.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as err:
            raise HermesConnectionError(str(err) or type(err).__name__) from err

    async def async_respond(
        self,
        text: str,
        *,
        conversation: str,
        instructions: str | None,
        model: str | None,
        session_key: str | None,
        timeout: float,
    ) -> str:
        """Run one agent turn and return the assistant's final text."""
        payload: dict[str, Any] = {
            "input": text,
            "conversation": conversation,
            "store": True,
        }
        if instructions:
            payload["instructions"] = instructions
        if model:
            payload["model"] = model
        _LOGGER.debug("[timing] Sending to %s: %r", conversation, text)
        sent = headers_at = time.monotonic()

        try:
            async with self._session.post(
                f"{self._base}/v1/responses",
                json=payload,
                headers=self._headers(session_key),
                timeout=aiohttp.ClientTimeout(total=timeout),
            ) as resp:
                headers_at = time.monotonic()
                _LOGGER.debug(
                    "[timing] Hermes responded with HTTP %s after %.2f s",
                    resp.status,
                    headers_at - sent,
                )
                if resp.status in (401, 403):
                    raise HermesAuthError("Invalid API_SERVER_KEY")
                try:
                    data = await resp.json(content_type=None)
                except ValueError:
                    data = None
                if not isinstance(data, dict):
                    raise HermesError(f"HTTP {resp.status}: non-JSON response")
                if resp.status >= 400:
                    error = data.get("error")
                    message = error.get("message") if isinstance(error, dict) else error
                    raise HermesError(f"HTTP {resp.status}: {message}")
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise HermesConnectionError(str(err) or type(err).__name__) from err

        reply = extract_output_text(data)
        _LOGGER.debug(
            "[timing] Hermes reply body read in %.2f s, %.2f s total, in %s: %r",
            time.monotonic() - headers_at,
            time.monotonic() - sent,
            conversation,
            reply,
        )
        return reply

    async def async_respond_stream(
        self,
        text: str,
        *,
        conversation: str,
        instructions: str | None,
        model: str | None,
        session_key: str | None,
        timeout: float,
    ) -> AsyncIterator[TextDelta]:
        """Run one agent turn and yield the reply as Hermes writes it.

        The same errors async_respond raises can arrive after some text was
        already yielded. A gateway too old to stream answers with plain JSON,
        which arrives as a single delta.
        """
        payload: dict[str, Any] = {
            "input": text,
            "conversation": conversation,
            "store": True,
            "stream": True,
        }
        if instructions:
            payload["instructions"] = instructions
        if model:
            payload["model"] = model
        _LOGGER.debug("[timing] Sending to %s: %r", conversation, text)
        sent = time.monotonic()

        try:
            async with self._session.post(
                f"{self._base}/v1/responses",
                json=payload,
                headers=self._headers(session_key),
                timeout=aiohttp.ClientTimeout(total=timeout),
            ) as resp:
                if resp.status in (401, 403):
                    raise HermesAuthError("Invalid API_SERVER_KEY")
                if "text/event-stream" not in (resp.content_type or ""):
                    async for delta in self._respond_json(resp, conversation, sent):
                        yield delta
                    return
                if resp.status >= 400:
                    await self._raise_http_error(resp)
                _LOGGER.debug(
                    "[timing] Hermes responded with HTTP %s after %.2f s",
                    resp.status,
                    time.monotonic() - sent,
                )
                decoder = codecs.getincrementaldecoder("utf-8")()
                buf = ""
                event = ""
                async for chunk in resp.content:
                    buf += decoder.decode(chunk)
                    while "\n" in buf:
                        line, buf = buf.split("\n", 1)
                        if not line:
                            event = ""
                            continue
                        if line.startswith(":"):
                            continue  # keepalive comment
                        if line.startswith("event:"):
                            event = line[6:].strip()
                            continue
                        if not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if data == "[DONE]":
                            return
                        try:
                            frame = json.loads(data)
                        except ValueError:
                            continue
                        if not isinstance(frame, dict):
                            continue
                        kind = frame.get("type") or event
                        if kind == "response.output_text.delta":
                            piece = frame.get("delta")
                            if isinstance(piece, str) and piece:
                                yield TextDelta(piece)
                        elif kind == "response.failed":
                            raise HermesError(_failed_message(frame))
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise HermesConnectionError(str(err) or type(err).__name__) from err

    async def _respond_json(
        self, resp: aiohttp.ClientResponse, conversation: str, sent: float
    ) -> AsyncIterator[TextDelta]:
        """Yield a plain JSON answer as one delta: a gateway that ignores stream."""
        _LOGGER.debug(
            "[timing] Hermes responded with HTTP %s after %.2f s",
            resp.status,
            time.monotonic() - sent,
        )
        try:
            data = await resp.json(content_type=None)
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise HermesError(f"HTTP {resp.status}: non-JSON response")
        if resp.status >= 400:
            error = data.get("error")
            message = error.get("message") if isinstance(error, dict) else error
            raise HermesError(f"HTTP {resp.status}: {message}")
        reply = extract_output_text(data)
        _LOGGER.debug(
            "[timing] Hermes reply body read in %.2f s total, in %s: %r",
            time.monotonic() - sent,
            conversation,
            reply,
        )
        if reply:
            yield TextDelta(reply)

    async def _raise_http_error(self, resp: aiohttp.ClientResponse) -> None:
        """Raise the error an HTTP error status carries in its JSON body."""
        try:
            data = await resp.json(content_type=None)
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise HermesError(f"HTTP {resp.status}: non-JSON response")
        error = data.get("error")
        message = error.get("message") if isinstance(error, dict) else error
        raise HermesError(f"HTTP {resp.status}: {message}")


def extract_output_text(data: dict[str, Any]) -> str:
    """Return the text of the last assistant message in a Responses payload.

    Hermes replays already-executed tool calls as function_call /
    function_call_output items before the final message, so only the last
    message item is the spoken answer.
    """
    for item in reversed(_list(data.get("output"))):
        if not isinstance(item, dict) or item.get("type") != "message":
            continue
        parts = [
            part.get("text")
            for part in _list(item.get("content"))
            if isinstance(part, dict) and part.get("type") in ("output_text", "text")
        ]
        text = "".join(p for p in parts if isinstance(p, str)).strip()
        if text:
            return text
    return ""


def _failed_message(frame: dict[str, Any]) -> str:
    """The error text of a response.failed event."""
    response = frame.get("response")
    error = response.get("error") if isinstance(response, dict) else None
    if isinstance(error, dict):
        error = error.get("message")
    return str(error) if error else "The agent run failed."


def _list(value: Any) -> list[Any]:
    """The value if it is a list, else empty, for loosely shaped JSON."""
    return value if isinstance(value, list) else []
