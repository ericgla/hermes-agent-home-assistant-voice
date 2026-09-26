"""The hermes_conversation.ask action, for automations and scripts."""

from __future__ import annotations

from typing import TYPE_CHECKING

import voluptuous as vol

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.util.ulid import ulid_now

from .api import HermesAuthError, HermesError
from .const import (
    ATTR_CONFIG_ENTRY_ID,
    ATTR_CONVERSATION,
    ATTR_INSTRUCTIONS,
    ATTR_MESSAGE,
    CONF_MODEL,
    CONF_SESSION_KEY,
    CONF_TIMEOUT,
    DEFAULT_TIMEOUT,
    DOMAIN,
    SERVICE_ASK,
)

if TYPE_CHECKING:
    from . import HermesConfigEntry

ASK_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
        vol.Required(ATTR_MESSAGE): cv.string,
        vol.Optional(ATTR_CONVERSATION): cv.string,
        vol.Optional(ATTR_INSTRUCTIONS): cv.string,
    }
)


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the ask action."""

    async def async_ask(call: ServiceCall) -> ServiceResponse:
        """Send a message to Hermes and wait for the whole answer.

        Unlike conversation.process, this skips the voice instructions and
        never hands off, so a slow agent turn still returns its answer.
        """
        entry = _get_entry(hass, call.data.get(ATTR_CONFIG_ENTRY_ID))
        options = entry.options
        conversation = (
            call.data.get(ATTR_CONVERSATION) or f"homeassistant-ask-{ulid_now()}"
        )
        try:
            text = await entry.runtime_data.client.async_respond(
                call.data[ATTR_MESSAGE],
                conversation=conversation,
                instructions=call.data.get(ATTR_INSTRUCTIONS),
                model=options.get(CONF_MODEL) or None,
                session_key=options.get(CONF_SESSION_KEY) or None,
                timeout=float(options.get(CONF_TIMEOUT, DEFAULT_TIMEOUT)),
            )
        except HermesAuthError as err:
            entry.async_start_reauth(hass)
            raise HomeAssistantError("Hermes rejected the API key") from err
        except HermesError as err:
            raise HomeAssistantError(f"Hermes request failed: {err}") from err
        return {"text": text, "conversation": conversation}

    hass.services.async_register(
        DOMAIN,
        SERVICE_ASK,
        async_ask,
        schema=ASK_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )


def _get_entry(hass: HomeAssistant, entry_id: str | None) -> HermesConfigEntry:
    """The entry to ask, which may be left out when there's only one."""
    if entry_id:
        entry = hass.config_entries.async_get_entry(entry_id)
        if entry is None or entry.domain != DOMAIN:
            raise ServiceValidationError(f"No Hermes gateway with entry ID {entry_id}")
    else:
        entries = hass.config_entries.async_entries(DOMAIN)
        if len(entries) != 1:
            raise ServiceValidationError(
                "More than one Hermes gateway is set up; choose one with config_entry_id"
                if entries
                else "No Hermes gateway is set up"
            )
        entry = entries[0]
    if entry.state is not ConfigEntryState.LOADED:
        raise ServiceValidationError(f"The Hermes gateway {entry.title} isn't loaded")
    return entry
