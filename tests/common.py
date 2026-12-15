"""Shared constants and payloads for the Hermes tests."""

import json

from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

URL = "http://10.0.1.2:8642"
MODELS = f"{URL}/v1/models"
RESPONSES = f"{URL}/v1/responses"
HEALTH = f"{URL}/health/detailed"
ENTITY_ID = "conversation.hermes_agent"

# Trimmed from a real Hermes 0.21.5 GET /health/detailed.
HEALTH_REPORT = {
    "status": "ok",
    "readiness": {
        "status": "ok",
        "checks": {
            "state_db": {"status": "ok"},
            "model": {"status": "ok"},
            "disk": {"status": "ok", "used_percent": 58.1, "free_bytes": 202989023232},
            "gateway": {"status": "ok", "state": "running"},
        },
    },
    "platform": "hermes-agent",
    "version": "0.21.5",
    "gateway_state": "running",
    "platforms": {
        "api_server": {"state": "connected", "error_message": None},
        "telegram": {
            "state": "retrying",
            "error_code": "telegram-bot-token_lock",
            "error_message": "Telegram bot token already in use (PID 52551).",
        },
        "discord": {"state": "connected", "error_message": None},
    },
    "active_agents": 2,
    "gateway_busy": True,
    "exit_reason": None,
    "pid": 242,
}


def hermes_response(text: str) -> dict:
    """A Hermes Responses payload with a replayed tool call before the answer."""
    return {
        "id": "resp_1",
        "object": "response",
        "status": "completed",
        "output": [
            {"type": "function_call", "name": "ha_call_service", "call_id": "c1"},
            {"type": "function_call_output", "call_id": "c1", "output": "ok"},
            {
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": text}],
            },
        ],
    }


def posts(aioclient_mock: AiohttpClientMocker) -> list[tuple]:
    """The POST requests made so far."""
    return [c for c in aioclient_mock.mock_calls if c[0] == "POST"]


SSE_HEADERS = {"content-type": "text/event-stream"}


def sse_frame(event: str, **fields) -> str:
    """One SSE frame with a JSON payload."""
    return f"event: {event}\ndata: {json.dumps({'type': event, **fields})}\n\n"


def sse_delta(text: str) -> str:
    """A response.output_text.delta frame carrying part of the answer."""
    return sse_frame("response.output_text.delta", delta=text)


def hermes_sse(*deltas: str, failed: str | None = None) -> str:
    """A /v1/responses event-stream body carrying the given text deltas."""
    body = sse_frame("response.created")
    body += "".join(sse_delta(text) for text in deltas)
    if failed is not None:
        body += sse_frame("response.failed", response={"error": failed})
    else:
        body += sse_frame("response.completed")
    return body
