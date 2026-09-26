"""Fixtures for Hermes Agent Conversation tests."""

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from .common import HEALTH, HEALTH_REPORT, MODELS, URL
from custom_components.hermes_conversation.const import (
    CONF_API_KEY,
    CONF_PROMPT,
    CONF_SESSION_KEY,
    CONF_TIMEOUT,
    CONF_URL,
    DEFAULT_PROMPT,
    DOMAIN,
)


@pytest.fixture(autouse=True)
async def auto_setup(hass: HomeAssistant, enable_custom_integrations) -> None:
    """Load custom_components/ and the core component conversation relies on."""
    assert await async_setup_component(hass, "homeassistant", {})


@pytest.fixture(autouse=True)
def mock_health(aioclient_mock: AiohttpClientMocker) -> None:
    """Answer health checks, which run whenever an entry is set up.

    Mocks match in the order they're added, so a test that needs a different
    health report calls aioclient_mock.clear_requests() first.
    """
    aioclient_mock.get(HEALTH, json=HEALTH_REPORT)


@pytest.fixture
def mock_entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Hermes Agent",
        minor_version=3,
        data={CONF_URL: URL, CONF_API_KEY: "secret"},
        options={
            CONF_PROMPT: DEFAULT_PROMPT,
            CONF_TIMEOUT: 30,
            CONF_SESSION_KEY: "homeassistant:assist",
        },
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
async def setup_entry(
    hass: HomeAssistant, mock_entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> MockConfigEntry:
    aioclient_mock.get(MODELS, json={"data": [{"id": "hermes-agent"}]})
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    return mock_entry
