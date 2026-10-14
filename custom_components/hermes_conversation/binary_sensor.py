"""Binary sensors for whether the Hermes gateway is up and healthy."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import HermesConfigEntry
from .entity import HermesHealthEntity, health_checks

CONNECTIVITY = BinarySensorEntityDescription(
    key="connectivity", device_class=BinarySensorDeviceClass.CONNECTIVITY
)
PROBLEM = BinarySensorEntityDescription(
    key="problem",
    translation_key="status",
    device_class=BinarySensorDeviceClass.PROBLEM,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HermesConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the health binary sensors."""
    coordinator = entry.runtime_data.coordinator
    async_add_entities(
        [
            HermesConnectivitySensor(coordinator, CONNECTIVITY),
            HermesProblemSensor(coordinator, PROBLEM),
        ]
    )


class HermesConnectivitySensor(HermesHealthEntity, BinarySensorEntity):
    """On while the gateway answers health checks.

    Stays available when the gateway is down, so automations see it turn off.
    """

    @property
    def available(self) -> bool:
        """Always available; being unreachable is the state."""
        return True

    @property
    def is_on(self) -> bool:
        """Return whether the last health check succeeded."""
        return self.coordinator.last_update_success


class HermesProblemSensor(HermesHealthEntity, BinarySensorEntity):
    """On when Hermes reports that one of its readiness checks is failing."""

    @property
    def is_on(self) -> bool | None:
        """Return whether Hermes reports a problem."""
        status = (self.coordinator.data or {}).get("status")
        return status != "ok" if isinstance(status, str) else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the failing checks and what Hermes says about them."""
        failing = {
            name: check.get("detail") or check.get("status")
            for name, check in health_checks(self.coordinator.data or {}).items()
            if check.get("status") != "ok"
        }
        return {"failing_checks": failing}
