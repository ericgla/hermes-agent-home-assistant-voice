"""Home Assistant speech-to-text provider backed by Hermes."""

from collections.abc import AsyncIterable
import logging

from homeassistant.components import stt
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import HermesConfigEntry
from .audio_api import AUDIO_LANGUAGES, MAX_PCM_BYTES, HermesAudioClient, HermesAudioError
from .entity import hermes_device_info

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HermesConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Register STT only when the audio endpoint is configured."""
    if client := entry.runtime_data.audio_client:
        async_add_entities([HermesSTT(entry, client)])


class HermesSTT(stt.SpeechToTextEntity):
    """Capture a bounded utterance and delegate transcription to Hermes."""

    _attr_has_entity_name = True
    _attr_name = "Speech to text"

    def __init__(self, entry: HermesConfigEntry, client: HermesAudioClient) -> None:
        self._client = client
        self._attr_unique_id = f"{entry.entry_id}-stt"
        self._attr_device_info = hermes_device_info(entry)

    @property
    def supported_languages(self) -> list[str]:
        return list(AUDIO_LANGUAGES)

    @property
    def supported_formats(self) -> list[stt.AudioFormats]:
        return [stt.AudioFormats.WAV]

    @property
    def supported_codecs(self) -> list[stt.AudioCodecs]:
        return [stt.AudioCodecs.PCM]

    @property
    def supported_bit_rates(self) -> list[stt.AudioBitRates]:
        return [stt.AudioBitRates.BITRATE_16]

    @property
    def supported_sample_rates(self) -> list[stt.AudioSampleRates]:
        return [stt.AudioSampleRates.SAMPLERATE_16000]

    @property
    def supported_channels(self) -> list[stt.AudioChannels]:
        return [stt.AudioChannels.CHANNEL_MONO]

    async def async_process_audio_stream(
        self, metadata: stt.SpeechMetadata, stream: AsyncIterable[bytes]
    ) -> stt.SpeechResult:
        """Hermes accepts a completed WAV; Assist handles end-of-speech."""
        if not self.check_metadata(metadata):
            return stt.SpeechResult(None, stt.SpeechResultState.ERROR)
        pcm = bytearray()
        try:
            async for chunk in stream:
                if len(pcm) + len(chunk) > MAX_PCM_BYTES:
                    raise HermesAudioError("Recording exceeds the two-minute limit")
                pcm.extend(chunk)
            # Silence is not a request for the conversation agent.
            if not pcm:
                return stt.SpeechResult("", stt.SpeechResultState.SUCCESS)
            transcript = await self._client.async_transcribe(bytes(pcm))
        except (HermesAudioError, OSError):
            _LOGGER.warning("Hermes speech recognition failed")
            return stt.SpeechResult(None, stt.SpeechResultState.ERROR)
        return stt.SpeechResult(transcript, stt.SpeechResultState.SUCCESS)
