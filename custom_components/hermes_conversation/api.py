"""Minimal client for the Hermes Agent API server (OpenAI Responses API)."""

from __future__ import annotations

import asyncio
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


def _list(value: Any) -> list[Any]:
    """The value if it is a list, else empty, for loosely shaped JSON."""
    return value if isinstance(value, list) else []
