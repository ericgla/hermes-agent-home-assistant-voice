"""Polls the Hermes gateway's health report."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import HermesAuthError, HermesClient, HermesError
from .const import DOMAIN, HEALTH_INTERVAL

if TYPE_CHECKING:
    from . import HermesConfigEntry

_LOGGER = logging.getLogger(__name__)


class HermesHealthCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Fetches GET /health/detailed once a minute."""

    config_entry: HermesConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: HermesConfigEntry, client: HermesClient
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} health",
            update_interval=HEALTH_INTERVAL,
        )
        self.client = client

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            return await self.client.async_health()
        except HermesAuthError as err:
            raise ConfigEntryAuthFailed("Hermes rejected the API key") from err
        except HermesError as err:
            raise UpdateFailed(f"Hermes health check failed: {err}") from err
