"""Shared constants and payloads for the Hermes tests."""

from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

URL = "http://10.0.1.2:8642"
MODELS = f"{URL}/v1/models"
RESPONSES = f"{URL}/v1/responses"
HEALTH = f"{URL}/health/detailed"
ENTITY_ID = "conversation.hermes_agent"
SYSTEM1_URL = "http://10.0.1.4:8090"
SYSTEM1 = f"{SYSTEM1_URL}/v1/systemone"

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
