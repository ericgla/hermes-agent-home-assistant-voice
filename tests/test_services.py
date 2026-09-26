"""Tests for the hermes_conversation.ask action."""

import asyncio

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.setup import async_setup_component

from .common import HEALTH_REPORT, RESPONSES, hermes_response, posts
from custom_components.hermes_conversation.const import (
    CONF_API_KEY,
    CONF_HANDOFF,
    CONF_MODEL,
    CONF_URL,
    DOMAIN,
)


async def _ask(hass: HomeAssistant, **data):
    return await hass.services.async_call(
        DOMAIN, "ask", data, blocking=True, return_response=True
    )


async def test_ask_returns_the_answer(
    hass: HomeAssistant, setup_entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    hass.config_entries.async_update_entry(
        setup_entry, options={**setup_entry.options, CONF_MODEL: "my-model"}
    )
    await hass.async_block_till_done()
    aioclient_mock.post(RESPONSES, json=hermes_response("**You have 3 unread emails.**"))

    first = await _ask(hass, message="How many unread emails?")
    second = await _ask(hass, message="Anything else?")

    # Markdown is kept; automations may send it somewhere that renders it.
    assert first["text"] == "**You have 3 unread emails.**"
    assert first["conversation"].startswith("homeassistant-ask-")
    assert second["conversation"] != first["conversation"]

    _, _, body, headers = posts(aioclient_mock)[0]
    assert body["input"] == "How many unread emails?"
    assert body["conversation"] == first["conversation"]
    assert body["model"] == "my-model"
    # No spoken-reply instructions.
    assert "instructions" not in body
    assert headers["X-Hermes-Session-Key"] == "homeassistant:assist"


async def test_ask_continues_a_conversation_with_instructions(
    hass: HomeAssistant, setup_entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(RESPONSES, json=hermes_response("Done."))
    response = await _ask(
        hass,
        message="And the second one?",
        conversation="morning-briefing",
        instructions="Answer in plain text.",
    )
    assert response["conversation"] == "morning-briefing"
    body = posts(aioclient_mock)[0][2]
    assert body["conversation"] == "morning-briefing"
    assert body["instructions"] == "Answer in plain text."


async def test_ask_waits_past_the_voice_hand_off(
    hass: HomeAssistant, setup_entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    hass.config_entries.async_update_entry(
        setup_entry, options={**setup_entry.options, CONF_HANDOFF: 0.01}
    )
    await hass.async_block_till_done()

    async def slow(method, url, data):
        await asyncio.sleep(0.1)
        return AiohttpClientMockResponse(method, url, json=hermes_response("Finally."))

    aioclient_mock.post(RESPONSES, side_effect=slow)
    assert (await _ask(hass, message="Research this"))["text"] == "Finally."


async def test_ask_without_response_variable(
    hass: HomeAssistant, setup_entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(RESPONSES, json=hermes_response("Lights off."))
    await hass.services.async_call(
        DOMAIN, "ask", {"message": "Turn off the lights"}, blocking=True
    )
    assert len(posts(aioclient_mock)) == 1


@pytest.mark.parametrize(
    "mock_kwargs",
    [{"status": 500, "json": {"error": {"message": "boom"}}}, {"exc": asyncio.TimeoutError()}],
)
async def test_ask_errors(
    hass: HomeAssistant,
    setup_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    mock_kwargs,
) -> None:
    aioclient_mock.post(RESPONSES, **mock_kwargs)
    with pytest.raises(HomeAssistantError, match="Hermes request failed"):
        await _ask(hass, message="hello")


async def test_ask_rejected_key_starts_reauth(
    hass: HomeAssistant, setup_entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(RESPONSES, status=401, json={})
    with pytest.raises(HomeAssistantError, match="rejected the API key"):
        await _ask(hass, message="hello")
    await hass.async_block_till_done()
    assert list(setup_entry.async_get_active_flows(hass, {config_entries.SOURCE_REAUTH}))


async def test_ask_chooses_between_gateways(
    hass: HomeAssistant, setup_entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    other_url = "http://10.0.1.3:8642"
    other = MockConfigEntry(
        domain=DOMAIN,
        title="Hermes Office",
        minor_version=3,
        data={CONF_URL: other_url, CONF_API_KEY: "other"},
    )
    other.add_to_hass(hass)
    aioclient_mock.get(f"{other_url}/v1/models", json={"data": []})
    aioclient_mock.get(f"{other_url}/health/detailed", json=HEALTH_REPORT)
    assert await hass.config_entries.async_setup(other.entry_id)
    await hass.async_block_till_done()

    with pytest.raises(ServiceValidationError, match="More than one"):
        await _ask(hass, message="hello")

    aioclient_mock.post(f"{other_url}/v1/responses", json=hermes_response("Hi."))
    response = await _ask(hass, message="hello", config_entry_id=other.entry_id)
    assert response["text"] == "Hi."
    _, url, _, headers = posts(aioclient_mock)[0]
    assert url.host == "10.0.1.3"
    assert headers["Authorization"] == "Bearer other"


async def test_ask_unknown_or_unloaded_gateway(
    hass: HomeAssistant, setup_entry: MockConfigEntry
) -> None:
    with pytest.raises(ServiceValidationError, match="No Hermes gateway with entry ID"):
        await _ask(hass, message="hello", config_entry_id="nope")

    assert await hass.config_entries.async_unload(setup_entry.entry_id)
    with pytest.raises(ServiceValidationError, match="isn't loaded"):
        await _ask(hass, message="hello")


async def test_ask_without_any_gateway(hass: HomeAssistant) -> None:
    assert await async_setup_component(hass, DOMAIN, {})
    with pytest.raises(ServiceValidationError, match="No Hermes gateway is set up"):
        await _ask(hass, message="hello")
