"""Use a Hermes Agent gateway as a Home Assistant conversation agent."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import HermesAuthError, HermesClient, HermesConnectionError
from .const import (
    CONF_API_KEY,
    CONF_HANDOFF,
    CONF_PROMPT,
    CONF_TIMEOUT,
    CONF_URL,
    DEFAULT_HANDOFF,
    DEFAULT_PROMPT,
    DEFAULT_PROMPT_1_2,
    DEFAULT_TIMEOUT,
    DOMAIN,
)
from .coordinator import HermesHealthCoordinator
from .services import async_setup_services

PLATFORMS = [Platform.BINARY_SENSOR, Platform.CONVERSATION, Platform.SENSOR]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


@dataclass
class HermesData:
    """What a loaded entry keeps: the API client and its health poller."""

    client: HermesClient
    coordinator: HermesHealthCoordinator


type HermesConfigEntry = ConfigEntry[HermesData]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the integration's actions."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: HermesConfigEntry) -> bool:
    """Set up Hermes from a config entry."""
    client = HermesClient(
        async_get_clientsession(hass),
        entry.data[CONF_URL],
        entry.data[CONF_API_KEY],
    )
    try:
        await client.async_validate()
    except HermesAuthError as err:
        raise ConfigEntryAuthFailed("Hermes rejected the API key") from err
    except HermesConnectionError as err:
        raise ConfigEntryNotReady(f"Hermes not reachable: {err}") from err

    coordinator = HermesHealthCoordinator(hass, entry, client)
    # A failing health check shouldn't keep the conversation agent from loading.
    await coordinator.async_refresh()
    entry.runtime_data = HermesData(client, coordinator)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_migrate_entry(hass: HomeAssistant, entry: HermesConfigEntry) -> bool:
    """Migrate older config entries."""
    if entry.version > 1:
        return False
    if entry.minor_version < 2:
        # 1.2 added the background hand-off; the old 120 s default was a
        # hard ceiling on the whole agent turn, so lift it with the hand-off.
        options = {**entry.options, CONF_HANDOFF: DEFAULT_HANDOFF}
        if options.get(CONF_TIMEOUT) == 120:
            options[CONF_TIMEOUT] = DEFAULT_TIMEOUT
        hass.config_entries.async_update_entry(entry, options=options, minor_version=2)
    if entry.minor_version < 3:
        # 1.3 reworded the default prompt so replies that need an answer end
        # in a question and others don't end in an offer.
        options = dict(entry.options)
        if options.get(CONF_PROMPT) == DEFAULT_PROMPT_1_2:
            options[CONF_PROMPT] = DEFAULT_PROMPT
        hass.config_entries.async_update_entry(entry, options=options, minor_version=3)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: HermesConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
