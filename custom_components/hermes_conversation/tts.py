"""Home Assistant text-to-speech provider backed by Hermes."""

import logging

from homeassistant.components import tts
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import HermesConfigEntry
from .audio_api import AUDIO_LANGUAGES, HermesAudioClient, HermesAudioError
from .entity import hermes_device_info

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HermesConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Register TTS only when the audio endpoint is configured."""
    if client := entry.runtime_data.audio_client:
        async_add_entities([HermesTTS(entry, client)])


class HermesTTS(tts.TextToSpeechEntity):
    """Return a synthesized audio file for Assist to play."""

    _attr_has_entity_name = True
    _attr_name = "Text to speech"

    def __init__(self, entry: HermesConfigEntry, client: HermesAudioClient) -> None:
        self._client = client
        self._attr_unique_id = f"{entry.entry_id}-tts"
        self._attr_device_info = hermes_device_info(entry)

    @property
    def default_language(self) -> str:
        return "en"

    @property
    def supported_languages(self) -> list[str]:
        return list(AUDIO_LANGUAGES)

    @property
    def supported_options(self) -> list[str]:
        return []

    @property
    def default_options(self) -> dict:
        return {}

    async def async_get_tts_audio(
        self, message: str, language: str, options: dict
    ) -> tuple[str | None, bytes | None]:
        """Use Hermes's configured voice; its API has no language override."""
        try:
            return await self._client.async_synthesize(message)
        except HermesAudioError:
            _LOGGER.warning("Hermes speech synthesis failed")
            return None, None
