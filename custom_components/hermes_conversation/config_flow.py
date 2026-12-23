"""Config flow for the Hermes Agent Conversation integration."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import HermesAuthError, HermesClient, HermesConnectionError
from .audio_api import (
    HermesAudioAuthError,
    HermesAudioClient,
    HermesAudioError,
    normalize_audio_url,
)
from .const import (
    CONF_API_KEY,
    CONF_AUDIO_URL,
    CONF_AUDIO_TOKEN,
    CONF_HANDOFF,
    CONF_MODEL,
    CONF_PROMPT,
    CONF_RESET_PHRASES,
    CONF_STREAM,
    CONF_IDLE_RESET,
    CONF_SESSION_KEY,
    CONF_TIMEOUT,
    CONF_URL,
    DEFAULT_HANDOFF,
    DEFAULT_PROMPT,
    DEFAULT_RESET_PHRASES,
    DEFAULT_STREAM,
    DEFAULT_IDLE_RESET,
    DEFAULT_SESSION_KEY,
    DEFAULT_TIMEOUT,
    DOMAIN,
    MAX_HANDOFF,
)

_LOGGER = logging.getLogger(__name__)

AUDIO_FIELDS = {
    vol.Optional(CONF_AUDIO_URL): TextSelector(
        TextSelectorConfig(type=TextSelectorType.URL)
    ),
    vol.Optional(CONF_AUDIO_TOKEN): TextSelector(
        TextSelectorConfig(type=TextSelectorType.PASSWORD)
    ),
}

USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_URL): TextSelector(
            TextSelectorConfig(type=TextSelectorType.URL)
        ),
        vol.Required(CONF_API_KEY): TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD)
        ),
        **AUDIO_FIELDS,
    }
)

# Leave the key blank to keep the current one, so it is never sent back
# to the browser as a suggested value.
RECONFIGURE_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_URL): TextSelector(
            TextSelectorConfig(type=TextSelectorType.URL)
        ),
        vol.Optional(CONF_API_KEY): TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD)
        ),
        **AUDIO_FIELDS,
    }
)

REAUTH_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_API_KEY): TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD)
        ),
    }
)


class HermesConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Hermes."""

    VERSION = 1
    MINOR_VERSION = 3

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the API server URL and key."""
        errors: dict[str, str] = {}
        if user_input is not None:
            user_input[CONF_URL] = user_input[CONF_URL].rstrip("/")
            self._async_abort_entries_match({CONF_URL: user_input[CONF_URL]})
            errors = await self._async_validate(user_input)
            if not errors:
                errors = await self._async_validate_audio(user_input)
            if not errors:
                return self.async_create_entry(
                    title="Hermes Agent",
                    data=user_input,
                    options={
                        CONF_PROMPT: DEFAULT_PROMPT,
                        CONF_TIMEOUT: DEFAULT_TIMEOUT,
                        CONF_HANDOFF: DEFAULT_HANDOFF,
                        CONF_SESSION_KEY: DEFAULT_SESSION_KEY,
                        CONF_IDLE_RESET: DEFAULT_IDLE_RESET,
                    },
                )

        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                USER_SCHEMA, self._safe_suggestions(user_input)
            ),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the API server URL or key of an existing entry."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            user_input[CONF_URL] = user_input[CONF_URL].rstrip("/")
            if not user_input.get(CONF_API_KEY):
                user_input[CONF_API_KEY] = entry.data[CONF_API_KEY]
            if user_input[CONF_URL] != entry.data[CONF_URL]:
                self._async_abort_entries_match({CONF_URL: user_input[CONF_URL]})
            errors = await self._async_validate(user_input)
            if not errors:
                errors = await self._async_validate_audio(user_input, entry.data)
            if not errors:
                return self.async_update_reload_and_abort(
                    entry, data_updates=user_input
                )

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                RECONFIGURE_SCHEMA, self._safe_suggestions(
                    user_input if user_input is not None else entry.data
                )
            ),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start re-authentication after Hermes rejected the API key."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a new API key."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = await self._async_validate({**entry.data, **user_input})
            if not errors:
                return self.async_update_reload_and_abort(
                    entry, data_updates=user_input
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=REAUTH_SCHEMA,
            description_placeholders={"url": entry.data[CONF_URL]},
            errors=errors,
        )

    async def _async_validate(self, user_input: dict[str, Any]) -> dict[str, str]:
        """Try the URL and key; return form errors, empty on success."""
        client = HermesClient(
            async_get_clientsession(self.hass),
            user_input[CONF_URL],
            user_input[CONF_API_KEY],
        )
        try:
            await client.async_validate()
        except HermesAuthError:
            return {"base": "invalid_auth"}
        except HermesConnectionError:
            return {"base": "cannot_connect"}
        except Exception:
            _LOGGER.exception("Unexpected error validating Hermes")
            return {"base": "unknown"}
        return {}

    @staticmethod
    def _safe_suggestions(data: Mapping[str, Any] | None) -> dict[str, Any]:
        """Never put stored or submitted secrets back into the browser form."""
        return {
            key: value
            for key, value in (data or {}).items()
            if key not in (CONF_API_KEY, CONF_AUDIO_TOKEN)
        }

    async def _async_validate_audio(
        self, user_input: dict[str, Any], existing: Mapping[str, Any] | None = None
    ) -> dict[str, str]:
        """Validate optional web audio credentials independently of the gateway."""
        existing = existing or {}
        raw_url = user_input.pop(CONF_AUDIO_URL, "") or ""
        token = user_input.pop(CONF_AUDIO_TOKEN, "") or ""
        if not raw_url.strip():
            if token:
                return {CONF_AUDIO_URL: "audio_url_required"}
            if existing.get(CONF_AUDIO_URL) or existing.get(CONF_AUDIO_TOKEN):
                # update_reload_and_abort merges data. Explicitly clear old secrets.
                user_input.update({CONF_AUDIO_URL: "", CONF_AUDIO_TOKEN: ""})
            return {}
        try:
            url = normalize_audio_url(raw_url)
        except ValueError:
            user_input[CONF_AUDIO_URL] = raw_url
            return {CONF_AUDIO_URL: "invalid_audio_url"}
        user_input[CONF_AUDIO_URL] = url
        if not token and url == existing.get(CONF_AUDIO_URL):
            token = existing.get(CONF_AUDIO_TOKEN, "")
        if not token:
            return {CONF_AUDIO_TOKEN: "audio_token_required"}
        try:
            client = HermesAudioClient(async_get_clientsession(self.hass), url, token)
            await client.async_validate()
        except ValueError:
            return {CONF_AUDIO_TOKEN: "invalid_audio_token"}
        except HermesAudioAuthError:
            return {CONF_AUDIO_TOKEN: "invalid_audio_auth"}
        except HermesAudioError:
            return {CONF_AUDIO_URL: "cannot_connect_audio"}
        user_input[CONF_AUDIO_TOKEN] = token
        return {}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlowWithReload:
        """Return the options flow."""
        return HermesOptionsFlow()


class HermesOptionsFlow(OptionsFlowWithReload):
    """Tune how Assist talks to Hermes; saving reloads the entry."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage the options."""
        if user_input is not None:
            # The form leaves out fields the user emptied. Store these as
            # empty so they stay off instead of falling back to the defaults.
            for field in (CONF_SESSION_KEY, CONF_RESET_PHRASES):
                user_input.setdefault(field, "")
            return self.async_create_entry(data=user_input)

        options = self.config_entry.options
        schema = vol.Schema(
            {
                vol.Optional(
                    CONF_PROMPT,
                    description={
                        "suggested_value": options.get(CONF_PROMPT, DEFAULT_PROMPT)
                    },
                ): TextSelector(TextSelectorConfig(multiline=True)),
                vol.Optional(
                    CONF_MODEL,
                    description={"suggested_value": options.get(CONF_MODEL)},
                ): TextSelector(),
                vol.Optional(
                    CONF_SESSION_KEY,
                    description={
                        "suggested_value": options.get(
                            CONF_SESSION_KEY, DEFAULT_SESSION_KEY
                        )
                    },
                ): TextSelector(),
                vol.Optional(
                    CONF_RESET_PHRASES,
                    description={
                        "suggested_value": options.get(
                            CONF_RESET_PHRASES, DEFAULT_RESET_PHRASES
                        )
                    },
                ): TextSelector(),
                vol.Required(
                    CONF_IDLE_RESET,
                    default=options.get(CONF_IDLE_RESET, DEFAULT_IDLE_RESET),
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=0,
                        max=1440,
                        step=1,
                        unit_of_measurement="min",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
                vol.Required(
                    CONF_HANDOFF,
                    default=options.get(CONF_HANDOFF, DEFAULT_HANDOFF),
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=0,
                        # Assist cancels a satellite turn at about 30 s.
                        max=MAX_HANDOFF,
                        step=1,
                        unit_of_measurement="s",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
                vol.Optional(
                    CONF_STREAM,
                    default=options.get(CONF_STREAM, DEFAULT_STREAM),
                ): bool,
                vol.Required(
                    CONF_TIMEOUT,
                    default=options.get(CONF_TIMEOUT, DEFAULT_TIMEOUT),
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=5,
                        max=1800,
                        step=5,
                        unit_of_measurement="s",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
            }
        )
        return self.async_show_form(
            step_id="init",
            data_schema=schema,
        )
