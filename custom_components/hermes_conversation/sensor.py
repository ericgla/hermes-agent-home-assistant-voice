"""Sensors for the Hermes gateway's health."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import HermesConfigEntry
from .entity import HermesHealthEntity, health_checks, platform_states


@dataclass(frozen=True, kw_only=True)
class HermesSensorDescription(SensorEntityDescription):
    """Reads a sensor's value, and optionally attributes, from a health report."""

    value_fn: Callable[[dict[str, Any]], Any]
    attrs_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = None


def _number(value: Any) -> float | None:
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _disconnected(data: dict[str, Any]) -> dict[str, str]:
    """Platforms that aren't connected, with why."""
    return {
        name: _text(platform.get("error_message")) or str(platform.get("state"))
        for name, platform in platform_states(data).items()
        if platform.get("state") != "connected"
    }


SENSORS = (
    HermesSensorDescription(
        key="active_agents",
        translation_key="active_agents",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda data: _number(data.get("active_agents")),
    ),
    HermesSensorDescription(
        key="disconnected_platforms",
        translation_key="disconnected_platforms",
        state_class=SensorStateClass.MEASUREMENT,
        # Gateways without /health/detailed don't list their platforms.
        value_fn=lambda data: (
            len(_disconnected(data)) if isinstance(data.get("platforms"), dict) else None
        ),
        attrs_fn=_disconnected,
    ),
    HermesSensorDescription(
        key="disk_usage",
        translation_key="disk_usage",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: _number(
            health_checks(data).get("disk", {}).get("used_percent")
        ),
    ),
    HermesSensorDescription(
        key="gateway_state",
        translation_key="gateway_state",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: _text(data.get("gateway_state")),
    ),
    HermesSensorDescription(
        key="version",
        translation_key="version",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: _text(data.get("version")),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HermesConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the health sensors."""
    coordinator = entry.runtime_data.coordinator
    async_add_entities(HermesSensor(coordinator, description) for description in SENSORS)


class HermesSensor(HermesHealthEntity, SensorEntity):
    """A value from the gateway's health report."""

    entity_description: HermesSensorDescription

    @property
    def native_value(self) -> Any:
        """Return the value from the latest report."""
        return self.entity_description.value_fn(self.coordinator.data or {})

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return extra detail, such as why platforms are disconnected."""
        if self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(self.coordinator.data or {})
