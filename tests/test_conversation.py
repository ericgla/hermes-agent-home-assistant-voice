"""Tests for the Hermes config flow and conversation agent."""

import asyncio
import pathlib
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_mock_service,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)

from homeassistant import config_entries
from homeassistant.components import conversation
from homeassistant.components.assist_satellite import AssistSatelliteEntityFeature
from homeassistant.components.media_player import MediaPlayerEntityFeature
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import Context, HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
)
from homeassistant.loader import async_get_integration

from custom_components.hermes_conversation.api import HermesError, TextDelta
from custom_components.hermes_conversation.const import (
    CONF_API_KEY,
    CONF_HANDOFF,
    CONF_MODEL,
    CONF_PROMPT,
    CONF_RESET_PHRASES,
    CONF_STREAM,
    CONF_SESSION_KEY,
    CONF_TIMEOUT,
    CONF_URL,
    DEFAULT_HANDOFF,
    DEFAULT_PROMPT,
    DEFAULT_PROMPT_1_2,
    DEFAULT_TIMEOUT,
    DOMAIN,
    HANDOFF_MESSAGE,
    RESET_MESSAGE,
    UNSPEAKABLE_MESSAGE,
)

from custom_components.hermes_conversation.conversation import (
    _ReplyStream,
    _SentenceChunker,
    _speakable,
)

from .common import (
    ENTITY_ID,
    HEALTH,
    MODELS,
    RESPONSES,
    SSE_HEADERS,
    URL,
    hermes_response,
    hermes_sse,
    posts,
    sse_delta,
    sse_frame,
)

async def _converse(hass: HomeAssistant, text: str, **kwargs):
    return await conversation.async_converse(
        hass, text, kwargs.pop("conversation_id", None), Context(),
        agent_id=ENTITY_ID, **kwargs,
    )


# --- config flow ----------------------------------------------------------


async def test_config_flow_creates_entry(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(MODELS, json={"data": []})
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_URL: URL + "/", CONF_API_KEY: "secret"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_URL: URL, CONF_API_KEY: "secret"}
    assert result["options"][CONF_PROMPT] == DEFAULT_PROMPT
    assert aioclient_mock.mock_calls[0][3]["Authorization"] == "Bearer secret"


@pytest.mark.parametrize(
    ("mock_kwargs", "error"),
    [
        ({"status": 401}, "invalid_auth"),
        ({"exc": asyncio.TimeoutError()}, "cannot_connect"),
        ({"status": 500}, "cannot_connect"),
    ],
)
async def test_config_flow_errors(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_kwargs, error
) -> None:
    aioclient_mock.get(MODELS, **mock_kwargs)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_URL: URL, CONF_API_KEY: "bad"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}


async def test_reconfigure_changes_url(
    hass: HomeAssistant, setup_entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    new_url = "http://192.168.1.10:8642"
    aioclient_mock.get(f"{new_url}/v1/models", json={"data": []})
    aioclient_mock.get(f"{new_url}/health/detailed", json={"status": "ok"})
    result = await setup_entry.start_reconfigure_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"

    # A blank key keeps the stored one.
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_URL: new_url + "/"}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert setup_entry.data == {CONF_URL: new_url, CONF_API_KEY: "secret"}
    assert aioclient_mock.mock_calls[-1][1].host == "192.168.1.10"
    assert aioclient_mock.mock_calls[-1][3]["Authorization"] == "Bearer secret"


async def test_reconfigure_bad_key_keeps_entry(
    hass: HomeAssistant, setup_entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.clear_requests()
    aioclient_mock.get(MODELS, status=401)
    result = await setup_entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_URL: URL, CONF_API_KEY: "wrong"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}
    assert setup_entry.data[CONF_API_KEY] == "secret"


async def test_options_flow(hass: HomeAssistant, setup_entry: MockConfigEntry) -> None:
    result = await hass.config_entries.options.async_init(setup_entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_PROMPT: "Be brief.", CONF_MODEL: "claude-sonnet-5", CONF_TIMEOUT: 60},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_entry.options[CONF_MODEL] == "claude-sonnet-5"


async def test_options_flow_cleared_fields_stay_off(
    hass: HomeAssistant, setup_entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    """Emptying the session key or reset phrases turns them off for good."""
    result = await hass.config_entries.options.async_init(setup_entry.entry_id)
    await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_TIMEOUT: 60}
    )
    await hass.async_block_till_done()
    assert setup_entry.options[CONF_SESSION_KEY] == ""
    assert setup_entry.options[CONF_RESET_PHRASES] == ""

    # The form doesn't bring the defaults back.
    result = await hass.config_entries.options.async_init(setup_entry.entry_id)
    for key in (CONF_SESSION_KEY, CONF_RESET_PHRASES):
        field = next(k for k in result["data_schema"].schema if k == key)
        assert field.description == {"suggested_value": ""}

    aioclient_mock.post(RESPONSES, json=hermes_response("Okay."))
    await _converse(hass, "start over")
    _, _, body, headers = posts(aioclient_mock)[0]
    assert body["input"] == "start over"
    assert "X-Hermes-Session-Key" not in headers



# --- setup ----------------------------------------------------------------


async def test_ships_brand_icons(hass: HomeAssistant) -> None:
    integration = await async_get_integration(hass, DOMAIN)
    assert integration.has_branding
    brand = pathlib.Path(integration.file_path) / "brand"
    for name in ("icon.png", "icon@2x.png", "dark_icon.png", "dark_icon@2x.png"):
        assert (brand / name).is_file()


async def test_setup_bad_key_starts_reauth(
    hass: HomeAssistant, mock_entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(MODELS, status=401)
    await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_entry.state is ConfigEntryState.SETUP_ERROR

    (flow,) = mock_entry.async_get_active_flows(hass, {config_entries.SOURCE_REAUTH})
    assert flow["step_id"] == "reauth_confirm"

    # A key that's still wrong keeps the form open.
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {CONF_API_KEY: "still-wrong"}
    )
    assert result["errors"] == {"base": "invalid_auth"}

    aioclient_mock.clear_requests()
    aioclient_mock.get(MODELS, json={"data": []})
    aioclient_mock.get(HEALTH, json={"status": "ok"})
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {CONF_API_KEY: "new-secret"}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert mock_entry.data == {CONF_URL: URL, CONF_API_KEY: "new-secret"}
    assert mock_entry.state is ConfigEntryState.LOADED


async def test_setup_unreachable_retries(
    hass: HomeAssistant, mock_entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(MODELS, exc=asyncio.TimeoutError())
    await hass.config_entries.async_setup(mock_entry.entry_id)
    assert mock_entry.state is ConfigEntryState.SETUP_RETRY


# --- conversation ---------------------------------------------------------


async def test_converse_speaks_final_message(
    hass: HomeAssistant, setup_entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    assert hass.states.get(ENTITY_ID) is not None
    aioclient_mock.post(
        RESPONSES,
        json=hermes_response("**Done.** The [kitchen](http://x) lights are `off`."),
    )

    result = await _converse(hass, "turn off the kitchen lights", language="en")

    assert result.response.response_type.value == "action_done"
    assert (
        result.response.speech["plain"]["speech"]
        == "Done. The kitchen lights are off.\n\n"
    )
    assert result.continue_conversation is False

    _, url, body, headers = posts(aioclient_mock)[0]
    assert str(url) == RESPONSES
    assert body["input"] == "turn off the kitchen lights"
    assert body["conversation"] == f"homeassistant-{result.conversation_id}"
    assert body["store"] is True
    assert "model" not in body
    assert body["instructions"].startswith(DEFAULT_PROMPT)
    assert headers["Authorization"] == "Bearer secret"
    assert headers["X-Hermes-Session-Key"] == "homeassistant:assist"


async def test_follow_up_reuses_hermes_conversation(
    hass: HomeAssistant, setup_entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(RESPONSES, json=hermes_response("Which room?"))
    first = await _converse(hass, "turn on the lights")
    assert first.continue_conversation is True

    second = await _converse(hass, "the office", conversation_id=first.conversation_id)
    assert second.conversation_id == first.conversation_id

    names = [c[2]["conversation"] for c in posts(aioclient_mock)]
    assert names[0] == names[1]


async def test_device_area_and_model_passed(
    hass: HomeAssistant, setup_entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    hass.config_entries.async_update_entry(
        setup_entry, options={**setup_entry.options, CONF_MODEL: "my-model"}
    )
    await hass.async_block_till_done()

    area = ar.async_get(hass).async_create("Kitchen")
    satellite = dr.async_get(hass).async_get_or_create(
        config_entry_id=setup_entry.entry_id,
        identifiers={("esphome", "voice-pe")},
        name="Voice PE",
    )
    dr.async_get(hass).async_update_device(satellite.id, area_id=area.id)

    aioclient_mock.post(RESPONSES, json=hermes_response("Okay."))
    await _converse(hass, "lights off", device_id=satellite.id)

    body = posts(aioclient_mock)[0][2]
    assert 'voice device "Voice PE" in the Kitchen' in body["instructions"]
    assert body["model"] == "my-model"


@pytest.mark.parametrize(
    ("mock_kwargs", "speech"),
    [
        ({"exc": asyncio.TimeoutError()}, "Sorry, I couldn't reach Hermes in time."),
        ({"status": 401, "json": {}}, "Hermes rejected the API key."),
        (
            {"status": 500, "json": {"error": {"message": "boom"}}},
            "Sorry, Hermes had a problem.",
        ),
        ({"status": 502, "text": "<html>Bad Gateway</html>"}, "Sorry, Hermes had a problem."),
    ],
)
async def test_converse_errors_are_spoken(
    hass: HomeAssistant,
    setup_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    mock_kwargs,
    speech,
) -> None:
    aioclient_mock.post(RESPONSES, **mock_kwargs)
    result = await _converse(hass, "hello")
    assert result.response.response_type.value == "error"
    assert result.response.speech["plain"]["speech"] == speech


async def test_rejected_key_during_conversation_starts_reauth(
    hass: HomeAssistant, setup_entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(RESPONSES, status=401, json={})
    await _converse(hass, "hello")
    await hass.async_block_till_done()
    assert list(setup_entry.async_get_active_flows(hass, {config_entries.SOURCE_REAUTH}))


@pytest.mark.parametrize(
    "payload",
    [
        {"output": "oops"},
        {"output": ["oops", {"type": "message", "content": "oops"}]},
        {"output": [{"type": "message", "content": [None, {"type": "text", "text": 5}]}]},
    ],
)
async def test_malformed_reply_has_fallback(
    hass: HomeAssistant,
    setup_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    payload,
) -> None:
    aioclient_mock.post(RESPONSES, json=payload)
    result = await _converse(hass, "hello")
    assert result.response.speech["plain"]["speech"] == "Hermes didn't return an answer."


async def test_empty_reply_has_fallback(
    hass: HomeAssistant, setup_entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(RESPONSES, json={"output": []})
    result = await _converse(hass, "hello")
    assert result.response.speech["plain"]["speech"] == "Hermes didn't return an answer."


async def test_unload(hass: HomeAssistant, setup_entry: MockConfigEntry) -> None:
    assert await hass.config_entries.async_unload(setup_entry.entry_id)
    assert setup_entry.state is ConfigEntryState.NOT_LOADED


# --- background hand-off --------------------------------------------------

SATELLITE = "assist_satellite.voice_pe"


class SlowHermes:
    """A /v1/responses mock that answers only when released."""

    def __init__(self, text: str = "You have 3 unread emails.", **kwargs) -> None:
        self.release = asyncio.Event()
        self.text = text
        self.kwargs = kwargs

    async def __call__(self, method, url, data):
        await self.release.wait()
        kwargs = self.kwargs or {"json": hermes_response(self.text)}
        return AiohttpClientMockResponse(method, url, **kwargs)


@pytest.fixture
def handoff_entry(hass: HomeAssistant, setup_entry: MockConfigEntry) -> MockConfigEntry:
    hass.config_entries.async_update_entry(
        setup_entry, options={**setup_entry.options, CONF_HANDOFF: 0.05}
    )
    return setup_entry


@pytest.fixture
def announce_calls(hass: HomeAssistant):
    hass.states.async_set(
        SATELLITE, "idle", {"supported_features": AssistSatelliteEntityFeature.ANNOUNCE}
    )
    return async_mock_service(hass, "assist_satellite", "announce")


async def test_slow_reply_is_handed_off_and_announced(
    hass: HomeAssistant,
    handoff_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    announce_calls,
) -> None:
    await hass.async_block_till_done()
    slow = SlowHermes("**3** unread emails.")
    aioclient_mock.post(RESPONSES, side_effect=slow)

    result = await _converse(hass, "how many unread emails?", satellite_id=SATELLITE)

    assert result.response.speech["plain"]["speech"] == HANDOFF_MESSAGE
    assert result.continue_conversation is False
    assert announce_calls == []

    slow.release.set()
    await hass.async_block_till_done(wait_background_tasks=True)

    assert len(announce_calls) == 1
    assert announce_calls[0].data == {
        "entity_id": SATELLITE,
        "message": "3 unread emails.",
    }


async def test_handed_off_error_is_announced(
    hass: HomeAssistant,
    handoff_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    announce_calls,
) -> None:
    await hass.async_block_till_done()
    slow = SlowHermes(status=500, json={"error": {"message": "boom"}})
    aioclient_mock.post(RESPONSES, side_effect=slow)

    await _converse(hass, "do something slow", satellite_id=SATELLITE)
    slow.release.set()
    await hass.async_block_till_done(wait_background_tasks=True)

    assert announce_calls[0].data["message"] == "Sorry, Hermes had a problem."


async def test_handoff_without_satellite_notifies(
    hass: HomeAssistant, handoff_entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    await hass.async_block_till_done()
    slow = SlowHermes("Done.")
    aioclient_mock.post(RESPONSES, side_effect=slow)

    with patch(
        "custom_components.hermes_conversation.conversation."
        "persistent_notification.async_create"
    ) as notify:
        await _converse(hass, "typed in the HA UI")
        slow.release.set()
        await hass.async_block_till_done(wait_background_tasks=True)

    notify.assert_called_once_with(hass, "Done.", title="Hermes Agent")


async def test_request_during_handoff_uses_fresh_hermes_conversation(
    hass: HomeAssistant,
    handoff_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    announce_calls,
) -> None:
    await hass.async_block_till_done()
    slow = SlowHermes()
    aioclient_mock.post(RESPONSES, side_effect=slow)
    first = await _converse(hass, "slow thing", satellite_id=SATELLITE)

    aioclient_mock.clear_requests()
    aioclient_mock.post(RESPONSES, json=hermes_response("Lights on."))
    second = await _converse(
        hass, "turn on the lights", conversation_id=first.conversation_id
    )
    assert second.response.speech["plain"]["speech"] == "Lights on.\n\n"

    name = posts(aioclient_mock)[0][2]["conversation"]
    assert name.startswith(f"homeassistant-{first.conversation_id}-")

    slow.release.set()
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_handoff_disabled_waits(
    hass: HomeAssistant, setup_entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    hass.config_entries.async_update_entry(
        setup_entry, options={**setup_entry.options, CONF_HANDOFF: 0}
    )
    await hass.async_block_till_done()
    slow = SlowHermes("Finally.")
    aioclient_mock.post(RESPONSES, side_effect=slow)

    task = hass.async_create_task(_converse(hass, "slow"))
    await asyncio.sleep(0.1)
    assert not task.done()
    slow.release.set()
    assert (await task).response.speech["plain"]["speech"] == "Finally.\n\n"


async def test_migrate_1_1_raises_old_timeout(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=1,
        minor_version=1,
        data={CONF_URL: URL, CONF_API_KEY: "secret"},
        options={CONF_PROMPT: DEFAULT_PROMPT, CONF_TIMEOUT: 120},
    )
    entry.add_to_hass(hass)
    aioclient_mock.get(MODELS, json={"data": []})

    assert await hass.config_entries.async_setup(entry.entry_id)
    assert entry.minor_version == 3
    assert entry.options[CONF_TIMEOUT] == DEFAULT_TIMEOUT
    assert entry.options[CONF_HANDOFF] == DEFAULT_HANDOFF


@pytest.mark.parametrize(
    ("prompt", "expected"),
    [(DEFAULT_PROMPT_1_2, DEFAULT_PROMPT), ("Be brief.", "Be brief.")],
)
async def test_migrate_1_2_updates_unedited_prompt(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, prompt, expected
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=1,
        minor_version=2,
        data={CONF_URL: URL, CONF_API_KEY: "secret"},
        options={CONF_PROMPT: prompt, CONF_TIMEOUT: 30},
    )
    entry.add_to_hass(hass)
    aioclient_mock.get(MODELS, json={"data": []})

    assert await hass.config_entries.async_setup(entry.entry_id)
    assert entry.minor_version == 3
    assert entry.options == {CONF_PROMPT: expected, CONF_TIMEOUT: 30}


# --- follow-up questions after a hand-off ---------------------------------


@pytest.fixture
def conversation_satellite(hass: HomeAssistant):
    """A satellite that supports both announce and start_conversation."""
    hass.states.async_set(
        SATELLITE,
        "idle",
        {
            "supported_features": AssistSatelliteEntityFeature.ANNOUNCE
            | AssistSatelliteEntityFeature.START_CONVERSATION
        },
    )
    return {
        "start_conversation": async_mock_service(
            hass, "assist_satellite", "start_conversation"
        ),
        "announce": async_mock_service(hass, "assist_satellite", "announce"),
    }


async def _hand_off_question(hass, aioclient_mock, question: str):
    """Run a slow request whose late answer is `question`; return its POST body."""
    await hass.async_block_till_done()
    slow = SlowHermes(question)
    aioclient_mock.post(RESPONSES, side_effect=slow)
    result = await _converse(hass, "check my email", satellite_id=SATELLITE)
    assert result.response.speech["plain"]["speech"] == HANDOFF_MESSAGE
    slow.release.set()
    await hass.async_block_till_done(wait_background_tasks=True)
    body = posts(aioclient_mock)[0][2]
    aioclient_mock.clear_requests()
    return body


async def test_late_question_opens_mic_and_resumes_hermes_conversation(
    hass: HomeAssistant,
    handoff_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    conversation_satellite,
) -> None:
    question = "You have 3 unread emails. Want me to read them?"
    first = await _hand_off_question(hass, aioclient_mock, question)

    calls = conversation_satellite["start_conversation"]
    assert len(calls) == 1
    assert calls[0].data == {
        "entity_id": SATELLITE,
        "start_message": question,
        "extra_system_prompt": question,
    }
    assert conversation_satellite["announce"] == []

    # The satellite's follow-up arrives in a new HA conversation, carrying the
    # question as extra_system_prompt (what start_conversation does).
    aioclient_mock.post(RESPONSES, json=hermes_response("Which one first?"))
    reply = await _converse(
        hass, "yes please", satellite_id=SATELLITE, extra_system_prompt=question
    )
    body = posts(aioclient_mock)[0][2]
    assert body["conversation"] == first["conversation"]
    assert question not in body["instructions"]
    assert reply.continue_conversation is True

    # Further turns in that HA conversation stay on the same Hermes one.
    aioclient_mock.clear_requests()
    aioclient_mock.post(RESPONSES, json=hermes_response("Okay."))
    await _converse(
        hass, "the newest", conversation_id=reply.conversation_id, satellite_id=SATELLITE
    )
    assert posts(aioclient_mock)[0][2]["conversation"] == first["conversation"]


async def test_unrelated_request_after_question_starts_fresh(
    hass: HomeAssistant,
    handoff_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    conversation_satellite,
) -> None:
    first = await _hand_off_question(hass, aioclient_mock, "Shall I archive them?")

    # User ignored the question and later woke the device for something else.
    aioclient_mock.post(RESPONSES, json=hermes_response("It's sunny."))
    await _converse(hass, "what's the weather", satellite_id=SATELLITE)
    assert posts(aioclient_mock)[0][2]["conversation"] != first["conversation"]

    # The pending follow-up is gone, so a later matching prompt doesn't resume.
    aioclient_mock.clear_requests()
    aioclient_mock.post(RESPONSES, json=hermes_response("Okay."))
    await _converse(
        hass, "yes", satellite_id=SATELLITE, extra_system_prompt="Shall I archive them?"
    )
    assert posts(aioclient_mock)[0][2]["conversation"] != first["conversation"]


async def test_late_statement_is_announced_not_a_conversation(
    hass: HomeAssistant,
    handoff_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    conversation_satellite,
) -> None:
    await _hand_off_question(hass, aioclient_mock, "You have 3 unread emails.")
    assert conversation_satellite["start_conversation"] == []
    assert len(conversation_satellite["announce"]) == 1


async def test_late_question_falls_back_to_announce(
    hass: HomeAssistant,
    handoff_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    announce_calls,
) -> None:
    # Satellite without START_CONVERSATION support.
    await _hand_off_question(hass, aioclient_mock, "Want me to read them?")
    assert announce_calls[0].data["message"] == "Want me to read them?"


async def test_start_conversation_failure_falls_back_to_announce(
    hass: HomeAssistant,
    handoff_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    conversation_satellite,
) -> None:
    async def busy(call):
        raise HomeAssistantError("Satellite is busy")

    hass.services.async_register("assist_satellite", "start_conversation", busy)
    await _hand_off_question(hass, aioclient_mock, "Want me to read them?")
    assert conversation_satellite["announce"][0].data["message"] == (
        "Want me to read them?"
    )


async def test_cancelled_turn_still_announces_answer(
    hass: HomeAssistant,
    setup_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    announce_calls,
) -> None:
    """If Assist gives up before the hand-off, the answer is still delivered."""
    hass.config_entries.async_update_entry(
        setup_entry, options={**setup_entry.options, CONF_HANDOFF: 10}
    )
    await hass.async_block_till_done()
    slow = SlowHermes("Your next event is at 3 PM.")
    aioclient_mock.post(RESPONSES, side_effect=slow)

    turn = hass.async_create_task(_converse(hass, "next event?", satellite_id=SATELLITE))
    await asyncio.sleep(0.05)
    turn.cancel()
    with pytest.raises(asyncio.CancelledError):
        await turn

    slow.release.set()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert announce_calls[0].data["message"] == "Your next event is at 3 PM."


# --- start over -----------------------------------------------------------


async def test_start_over_resets_hermes_conversation(
    hass: HomeAssistant, setup_entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(RESPONSES, json=hermes_response("Sure."))
    first = await _converse(hass, "remember the number 7")
    original = posts(aioclient_mock)[0][2]["conversation"]

    reset = await _converse(hass, "Start over.", conversation_id=first.conversation_id)
    assert reset.response.speech["plain"]["speech"] == RESET_MESSAGE
    assert reset.conversation_id == first.conversation_id
    assert len(posts(aioclient_mock)) == 1  # Hermes wasn't asked

    await _converse(hass, "what number?", conversation_id=first.conversation_id)
    await _converse(hass, "and now?", conversation_id=first.conversation_id)
    fresh = [c[2]["conversation"] for c in posts(aioclient_mock)[1:]]
    assert fresh[0] != original
    assert fresh[0].startswith(original + "-")
    assert fresh[1] == fresh[0]


async def test_idle_timeout_starts_new_session(
    hass: HomeAssistant, setup_entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(RESPONSES, json=hermes_response("Sure."))
    clock = [1000.0]
    with patch(
        "custom_components.hermes_conversation.conversation.time.monotonic",
        side_effect=lambda: clock[0],
    ):
        first = await _converse(hass, "hello")
        clock[0] += 19 * 60
        await _converse(hass, "still there", conversation_id=first.conversation_id)
        clock[0] += 21 * 60
        await _converse(hass, "back again", conversation_id=first.conversation_id)
        await _converse(hass, "and more", conversation_id=first.conversation_id)
    names = [c[2]["conversation"] for c in posts(aioclient_mock)]
    assert names[1] == names[0]
    assert names[2] != names[0]
    assert names[3] == names[2]


async def test_custom_reset_phrases(
    hass: HomeAssistant, setup_entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    hass.config_entries.async_update_entry(
        setup_entry,
        options={**setup_entry.options, CONF_RESET_PHRASES: "clean slate, Let's begin again"},
    )
    await hass.async_block_till_done()
    aioclient_mock.post(RESPONSES, json=hermes_response("Hmm."))

    assert (await _converse(hass, "let's begin again!")).response.speech["plain"][
        "speech"
    ] == RESET_MESSAGE
    # The defaults no longer apply, and a phrase inside a sentence isn't a reset.
    await _converse(hass, "start over")
    await _converse(hass, "give me a clean slate recipe")
    assert len(posts(aioclient_mock)) == 2


async def test_start_over_cancels_pending_follow_up(
    hass: HomeAssistant,
    handoff_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    conversation_satellite,
) -> None:
    question = "Want me to read them?"
    first = await _hand_off_question(hass, aioclient_mock, question)

    await _converse(hass, "start over", satellite_id=SATELLITE, extra_system_prompt=question)
    aioclient_mock.post(RESPONSES, json=hermes_response("Okay."))
    await _converse(hass, "yes", satellite_id=SATELLITE, extra_system_prompt=question)
    assert posts(aioclient_mock)[0][2]["conversation"] != first["conversation"]


# --- device and music player context ----------------------------------------


def _media_player(hass, object_id, platform, area_id=None, device_id=None, *, features, state="idle"):
    entry = er.async_get(hass).async_get_or_create(
        "media_player", platform, object_id, suggested_object_id=object_id,
        device_id=device_id,
    )
    if area_id:
        er.async_get(hass).async_update_entity(entry.entity_id, area_id=area_id)
    hass.states.async_set(entry.entity_id, state, {"supported_features": features})
    return entry.entity_id


async def test_instructions_name_device_and_music_player(
    hass: HomeAssistant, setup_entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    area = ar.async_get(hass).async_create("Kitchen")
    satellite = dr.async_get(hass).async_get_or_create(
        config_entry_id=setup_entry.entry_id,
        identifiers={("esphome", "kitchen-dot")},
        name="Kitchen Voice Assistant",
    )
    dr.async_get(hass).async_update_device(satellite.id, area_id=area.id)

    # The satellite's own ESPHome player inherits the area from its device.
    _media_player(
        hass, "kitchen_voice_assistant", "esphome", device_id=satellite.id,
        features=MediaPlayerEntityFeature.PLAY_MEDIA,
    )
    # An offline Music Assistant player loses to an online one.
    _media_player(
        hass, "kitchen_old_mass", "music_assistant", area_id=area.id, state="unavailable",
        features=MediaPlayerEntityFeature.SEARCH_MEDIA,
    )
    mass = _media_player(
        hass, "kitchen_voice_assistant_2", "music_assistant", area_id=area.id,
        features=MediaPlayerEntityFeature.SEARCH_MEDIA
        | MediaPlayerEntityFeature.NEXT_TRACK
        | MediaPlayerEntityFeature.PLAY_MEDIA,
    )
    # Players elsewhere are ignored.
    _media_player(
        hass, "office_mass", "music_assistant", area_id="office",
        features=MediaPlayerEntityFeature.SEARCH_MEDIA,
    )

    aioclient_mock.post(RESPONSES, json=hermes_response("Skipping."))
    await _converse(hass, "next song", device_id=satellite.id)
    instructions = posts(aioclient_mock)[0][2]["instructions"]

    assert 'voice device "Kitchen Voice Assistant" in the Kitchen' in instructions
    assert f"For music in the Kitchen (play, pause, next or previous track, volume) use {mass}." in instructions
    assert "music_assistant.play_media" in instructions


async def test_instructions_without_music_player(
    hass: HomeAssistant, setup_entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    area = ar.async_get(hass).async_create("Garage")
    satellite = dr.async_get(hass).async_get_or_create(
        config_entry_id=setup_entry.entry_id,
        identifiers={("esphome", "garage")},
        name="Garage Voice",
    )
    dr.async_get(hass).async_update_device(satellite.id, area_id=area.id)

    aioclient_mock.post(RESPONSES, json=hermes_response("Okay."))
    await _converse(hass, "hello", device_id=satellite.id)
    instructions = posts(aioclient_mock)[0][2]["instructions"]
    assert 'voice device "Garage Voice" in the Garage' in instructions
    assert "For music" not in instructions


# --- streaming -------------------------------------------------------------


class SlowSSEHermes:
    """An SSE /v1/responses mock that answers only when released."""

    def __init__(self, *deltas: str, **kwargs) -> None:
        self.release = asyncio.Event()
        self.deltas = deltas
        self.kwargs = kwargs

    async def __call__(self, method, url, data):
        await self.release.wait()
        kwargs = self.kwargs or {
            "text": hermes_sse(*self.deltas),
            "headers": SSE_HEADERS,
        }
        return AiohttpClientMockResponse(method, url, **kwargs)


class GatedSSEResponse(AiohttpClientMockResponse):
    """An SSE response whose tail only arrives once the gate opens."""

    def __init__(self, method, url, head: str, gate: asyncio.Event, tail: str) -> None:
        super().__init__(method, url, text=head, headers=SSE_HEADERS)
        self._gate = gate
        self._tail = tail

    @property
    def content(self):
        head = self.response  # already bytes
        tail = self._tail.encode("utf-8")

        async def stream():
            yield head
            await self._gate.wait()
            if tail:
                yield tail

        return stream()


async def test_streamed_reply_is_spoken_sentence_by_sentence(
    hass: HomeAssistant, setup_entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    """Markdown is cleaned per sentence; each sentence is a chat log delta."""
    aioclient_mock.post(
        RESPONSES,
        text=hermes_sse("**Done.** The lights are `off`. ", "All set."),
        headers=SSE_HEADERS,
    )

    result = await _converse(hass, "turn off the kitchen lights", language="en")

    assert (
        result.response.speech["plain"]["speech"]
        == "Done. The lights are off.\n\nAll set.\n\n"
    )
    assert result.continue_conversation is False

    _, url, body, headers = posts(aioclient_mock)[0]
    assert str(url) == RESPONSES
    assert body["stream"] is True
    assert body["conversation"] == f"homeassistant-{result.conversation_id}"
    assert headers["X-Hermes-Session-Key"] == "homeassistant:assist"


async def test_streamed_question_keeps_mic_open(
    hass: HomeAssistant, setup_entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(
        RESPONSES, text=hermes_sse("Which ", "room?"), headers=SSE_HEADERS
    )
    result = await _converse(hass, "turn on the lights")
    assert result.continue_conversation is True


async def test_stream_slow_reply_is_handed_off_and_announced(
    hass: HomeAssistant,
    handoff_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    announce_calls,
) -> None:
    await hass.async_block_till_done()
    slow = SlowSSEHermes("**3** unread emails.")
    aioclient_mock.post(RESPONSES, side_effect=slow)

    result = await _converse(hass, "how many unread emails?", satellite_id=SATELLITE)

    assert result.response.speech["plain"]["speech"] == HANDOFF_MESSAGE
    assert announce_calls == []

    slow.release.set()
    await hass.async_block_till_done(wait_background_tasks=True)

    assert announce_calls[0].data["message"] == "3 unread emails."


async def test_stream_cancelled_mid_reply_announces_the_rest(
    hass: HomeAssistant,
    setup_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    announce_calls,
) -> None:
    """Assist gives up mid-reply: only the unsent part is announced later."""
    hass.config_entries.async_update_entry(
        setup_entry, options={**setup_entry.options, CONF_HANDOFF: 10}
    )
    await hass.async_block_till_done()
    gate = asyncio.Event()
    head = sse_frame("response.created") + sse_delta("First sentence. Second sentence.")
    tail = sse_delta(" Third one.") + sse_frame("response.completed")

    async def gated(method, url, data):
        return GatedSSEResponse(method, url, head, gate, tail)

    aioclient_mock.post(RESPONSES, side_effect=gated)

    turn = hass.async_create_task(
        _converse(hass, "tell me a story", satellite_id=SATELLITE)
    )
    await asyncio.sleep(0.05)  # the first sentence reaches the chat log
    turn.cancel()
    with pytest.raises(asyncio.CancelledError):
        await turn

    gate.set()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert announce_calls[0].data["message"] == "Second sentence. Third one."


async def test_stream_failed_mid_reply_ends_with_spoken_error(
    hass: HomeAssistant,
    setup_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """A run that fails after some text still ends the turn with a spoken error."""
    aioclient_mock.post(
        RESPONSES,
        text=hermes_sse("First sentence.", failed="boom"),
        headers=SSE_HEADERS,
    )
    result = await _converse(hass, "tell me a story")
    assert (
        result.response.speech["plain"]["speech"]
        == "First sentence.\n\nSorry, Hermes had a problem."
    )


async def test_stream_failed_before_any_text(
    hass: HomeAssistant,
    setup_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    aioclient_mock.post(
        RESPONSES, text=hermes_sse(failed="boom"), headers=SSE_HEADERS
    )
    result = await _converse(hass, "hello")
    assert result.response.response_type.value == "error"
    assert result.response.speech["plain"]["speech"] == "Sorry, Hermes had a problem."


async def test_stream_option_off_waits_for_the_whole_reply(
    hass: HomeAssistant, setup_entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    hass.config_entries.async_update_entry(
        setup_entry, options={**setup_entry.options, CONF_STREAM: False}
    )
    await hass.async_block_till_done()
    aioclient_mock.post(
        RESPONSES,
        json=hermes_response("**Done.** The [kitchen](http://x) lights are `off`."),
    )
    result = await _converse(hass, "turn off the kitchen lights")
    assert (
        result.response.speech["plain"]["speech"]
        == "Done. The kitchen lights are off."
    )
    assert "stream" not in posts(aioclient_mock)[0][2]


def test_chunker_hands_on_whole_clean_sentences() -> None:
    chunker = _SentenceChunker()
    assert chunker.feed("**Hello** there, ") == ""
    assert chunker.feed("world.\n") == "Hello there, world.\n\n"
    assert chunker.feed("How are you?") == ""
    assert chunker.flush() == "How are you?\n\n"


def test_chunker_holds_text_inside_an_open_code_fence() -> None:
    chunker = _SentenceChunker()
    # A sentence before the fence is handed on at once.
    assert chunker.feed("Done. ```py\nprint(1). ") == "Done.\n\n"
    # While the fence is open nothing new is spoken, mid-sentence or not.
    assert chunker.feed("more text. ") == ""
    # The code is dropped once the fence closes; what follows is spoken.
    assert chunker.feed("```\n") == ""
    assert chunker.feed("Then restart. ") == "Then restart.\n\n"
    assert chunker.flush() == ""


@pytest.mark.parametrize(
    ("text", "spoken"),
    [
        ("Run this:\n```sh\nls -la. x\n```\nThen restart.", "Run this:\nThen restart."),
        ("Unclosed:\n```\nrm x", "Unclosed:"),
        ("See https://example.com/a?b=c.", "See link."),
        ("See **https://example.com/a_(b)**, or <www.example.com>.", "See link, or link."),
        ("[Foo](https://x.org/Foo_(bar)) and ![a cat](http://x/c.png).", "Foo and a cat."),
        ("Done \u2705. Enjoy \U0001f468\u200d\U0001f469\u200d\U0001f467!", "Done. Enjoy!"),
        ("Step 1\ufe0f\u20e3 is \u2600\ufe0f sunny, 71\u00b0F.", "Step 1 is sunny, 71\u00b0F."),
        (
            "| Item | Price |\n|:-----|------:|\n| **Milk** | $2.50 |\n| Eggs | |",
            "Item, Price.\nMilk, $2.50.\nEggs.",
        ),
        ("It costs .5 or 3 | 4.", "It costs .5 or 3 | 4."),
        # Persian needs its zero-width non-joiner, Hindi its joiner.
        ("\u0645\u06cc\u200c\u0631\u0648\u0645 \u0915\u094d\u200d\u0937", "\u0645\u06cc\u200c\u0631\u0648\u0645 \u0915\u094d\u200d\u0937"),
    ],
)
def test_speakable(text: str, spoken: str) -> None:
    assert _speakable(text) == spoken


@pytest.mark.parametrize("size", [1, 2, 3, 7, 1000])
def test_chunker_never_splits_code_tables_or_links(size: int) -> None:
    """However the reply is cut into deltas, the same text is spoken."""
    reply = (
        "Here you go. \U0001f389\n\n```py\nprint('a. b')\n\nx = 1\n```\n\n"
        "| Name | Note |\n|---|---|\n| Dr. Who | Is it? Yes |\n\n"
        "Read [What is new? Part 2](https://x.org/a) or https://x.org/b. Bye!"
    )
    chunker = _SentenceChunker()
    pieces = [chunker.feed(reply[i : i + size]) for i in range(0, len(reply), size)]
    pieces.append(chunker.flush())
    assert "".join(pieces).split() == (
        "Here you go. Name, Note. Dr. Who, Is it? Yes. "
        "Read What is new? Part 2 or link. Bye!"
    ).split()


@pytest.mark.parametrize("stream", [True, False])
async def test_reply_with_only_code_says_so(
    hass: HomeAssistant,
    setup_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    stream: bool,
) -> None:
    hass.config_entries.async_update_entry(
        setup_entry, options={**setup_entry.options, CONF_STREAM: stream}
    )
    await hass.async_block_till_done()
    code = "```\nls\n```"
    if stream:
        aioclient_mock.post(RESPONSES, text=hermes_sse(code), headers=SSE_HEADERS)
    else:
        aioclient_mock.post(RESPONSES, json=hermes_response(code))
    result = await _converse(hass, "show me the command")
    assert result.response.speech["plain"]["speech"] == UNSPEAKABLE_MESSAGE


async def test_reply_stream_remainder_tracks_spoken_text() -> None:
    class FakeHermes:
        async def async_respond_stream(self, **kwargs):
            yield TextDelta("First sentence. Second ")
            yield TextDelta("sentence. Third one.")

    stream = _ReplyStream(FakeHermes(), "hi")
    task = asyncio.create_task(stream.run())

    kind, (sentence, raw_len) = await stream.next()
    assert kind == "text"
    assert sentence == "First sentence.\n\n"
    stream.mark_spoken(raw_len)
    assert stream.remainder == "Second sentence. Third one."

    kind, (sentence, raw_len) = await stream.next()
    assert kind == "text"
    assert sentence == "Second sentence.\n\n"
    stream.mark_spoken(raw_len)
    assert stream.remainder == "Third one."

    kind, (_, raw_len) = await stream.next()
    assert kind == "text"
    stream.mark_spoken(raw_len)
    kind, _ = await stream.next()
    assert kind == "done"
    assert await task == "First sentence. Second sentence. Third one."
    assert stream.error is None
    assert stream.remainder == ""


async def test_reply_stream_error_keeps_held_text() -> None:
    class FailingHermes:
        async def async_respond_stream(self, **kwargs):
            yield TextDelta("Partial. Then ")
            raise HermesError("boom")

    stream = _ReplyStream(FailingHermes(), "hi")
    task = asyncio.create_task(stream.run())

    kind, (sentence, _) = await stream.next()
    assert kind == "text"
    assert sentence == "Partial.\n\n"
    kind, (sentence, _) = await stream.next()
    assert kind == "text"
    assert sentence == "Then\n\n"
    kind, payload = await stream.next()
    assert kind == "error"
    assert isinstance(payload, HermesError)
    assert await task == "Partial. Then "
    assert isinstance(stream.error, HermesError)
