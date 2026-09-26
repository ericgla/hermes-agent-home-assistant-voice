"""Tests for the gateway health sensors."""

import asyncio

from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant

from .common import ENTITY_ID, HEALTH, HEALTH_REPORT, MODELS, URL

CONNECTIVITY = "binary_sensor.hermes_agent_connectivity"
PROBLEM = "binary_sensor.hermes_agent_problem"
ACTIVE_AGENTS = "sensor.hermes_agent_active_agents"
DISCONNECTED = "sensor.hermes_agent_disconnected_platforms"
DISK = "sensor.hermes_agent_disk_usage"
GATEWAY_STATE = "sensor.hermes_agent_gateway_state"
VERSION = "sensor.hermes_agent_version"


async def _setup(hass: HomeAssistant, entry: MockConfigEntry, aioclient_mock, **health):
    """Set up the entry with a given health response instead of the default."""
    aioclient_mock.clear_requests()
    aioclient_mock.get(MODELS, json={"data": []})
    aioclient_mock.get(HEALTH, **health)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def _poll(hass: HomeAssistant, entry: MockConfigEntry, aioclient_mock, **health):
    """Run the next health poll against a new response."""
    aioclient_mock.clear_requests()
    aioclient_mock.get(HEALTH, **health)
    await entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()


async def test_sensors_read_health_report(
    hass: HomeAssistant, setup_entry: MockConfigEntry
) -> None:
    assert hass.states.get(CONNECTIVITY).state == STATE_ON
    problem = hass.states.get(PROBLEM)
    assert problem.state == STATE_OFF
    assert problem.attributes["failing_checks"] == {}

    assert hass.states.get(ACTIVE_AGENTS).state == "2"
    assert hass.states.get(DISK).state == "58.1"
    assert hass.states.get(DISK).attributes["unit_of_measurement"] == "%"
    assert hass.states.get(GATEWAY_STATE).state == "running"
    assert hass.states.get(VERSION).state == "0.21.5"

    disconnected = hass.states.get(DISCONNECTED)
    assert disconnected.state == "1"
    assert disconnected.attributes["telegram"] == (
        "Telegram bot token already in use (PID 52551)."
    )


async def test_failing_check_is_a_problem(
    hass: HomeAssistant, mock_entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    report = {
        **HEALTH_REPORT,
        "status": "degraded",
        "readiness": {
            "status": "degraded",
            "checks": {
                "disk": {"status": "degraded", "detail": "less than 1 GB free"},
                "model": {"status": "degraded"},
                "config": {"status": "ok"},
            },
        },
    }
    await _setup(hass, mock_entry, aioclient_mock, json=report)

    problem = hass.states.get(PROBLEM)
    assert problem.state == STATE_ON
    assert problem.attributes["failing_checks"] == {
        "disk": "less than 1 GB free",
        "model": "degraded",
    }


async def test_unreachable_gateway_turns_connectivity_off(
    hass: HomeAssistant, setup_entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    await _poll(hass, setup_entry, aioclient_mock, exc=asyncio.TimeoutError())

    # Off rather than unavailable, so automations can react to it.
    assert hass.states.get(CONNECTIVITY).state == STATE_OFF
    assert hass.states.get(ACTIVE_AGENTS).state == STATE_UNAVAILABLE
    assert hass.states.get(PROBLEM).state == STATE_UNAVAILABLE

    await _poll(hass, setup_entry, aioclient_mock, json=HEALTH_REPORT)
    assert hass.states.get(CONNECTIVITY).state == STATE_ON
    assert hass.states.get(ACTIVE_AGENTS).state == "2"


async def test_failing_health_check_doesnt_block_the_agent(
    hass: HomeAssistant, mock_entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    await _setup(hass, mock_entry, aioclient_mock, status=500)
    assert mock_entry.state is ConfigEntryState.LOADED
    assert hass.states.get(ENTITY_ID) is not None
    assert hass.states.get(CONNECTIVITY).state == STATE_OFF


async def test_older_gateway_falls_back_to_basic_health(
    hass: HomeAssistant, mock_entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.clear_requests()
    aioclient_mock.get(MODELS, json={"data": []})
    aioclient_mock.get(HEALTH, status=404)
    aioclient_mock.get(f"{URL}/health", json={"status": "ok", "version": "0.19.0"})
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()

    assert hass.states.get(CONNECTIVITY).state == STATE_ON
    assert hass.states.get(PROBLEM).state == STATE_OFF
    assert hass.states.get(VERSION).state == "0.19.0"
    for entity_id in (ACTIVE_AGENTS, DISCONNECTED, DISK, GATEWAY_STATE):
        assert hass.states.get(entity_id).state == STATE_UNKNOWN


async def test_rejected_key_during_health_poll_starts_reauth(
    hass: HomeAssistant, setup_entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    await _poll(hass, setup_entry, aioclient_mock, status=401)
    assert list(setup_entry.async_get_active_flows(hass, {config_entries.SOURCE_REAUTH}))


async def test_malformed_report_leaves_sensors_unknown(
    hass: HomeAssistant, mock_entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    report = {
        "status": 1,
        "readiness": "oops",
        "platforms": ["oops"],
        "active_agents": "two",
        "version": None,
    }
    await _setup(hass, mock_entry, aioclient_mock, json=report)

    assert hass.states.get(CONNECTIVITY).state == STATE_ON
    for entity_id in (PROBLEM, ACTIVE_AGENTS, DISCONNECTED, DISK, GATEWAY_STATE, VERSION):
        assert hass.states.get(entity_id).state == STATE_UNKNOWN
