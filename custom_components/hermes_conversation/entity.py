"""Shared device and base entity for the Hermes gateway."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import HermesHealthCoordinator


def hermes_device_info(entry: ConfigEntry) -> DeviceInfo:
    """The device every Hermes entity of an entry belongs to."""
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name=entry.title,
        manufacturer="Nous Research",
        model="Hermes Agent",
        entry_type=DeviceEntryType.SERVICE,
    )


class HermesHealthEntity(CoordinatorEntity[HermesHealthCoordinator]):
    """An entity showing part of the gateway's health report."""

    _attr_has_entity_name = True

    def __init__(
        self, coordinator: HermesHealthCoordinator, description: EntityDescription
    ) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        self.entity_description = description
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        self._attr_device_info = hermes_device_info(entry)


def health_checks(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The readiness checks in a health report, keyed by name."""
    readiness = data.get("readiness")
    checks = readiness.get("checks") if isinstance(readiness, dict) else None
    if not isinstance(checks, dict):
        return {}
    return {name: c for name, c in checks.items() if isinstance(c, dict)}


def platform_states(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The messaging platforms in a health report, keyed by name."""
    platforms = data.get("platforms")
    if not isinstance(platforms, dict):
        return {}
    return {name: p for name, p in platforms.items() if isinstance(p, dict)}
