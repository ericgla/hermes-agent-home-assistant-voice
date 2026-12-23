"""Integration tests for the optional Hermes Assist audio providers."""

from unittest.mock import AsyncMock, patch


from homeassistant.components import stt
from homeassistant.config_entries import SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType

from custom_components.hermes_conversation.audio_api import HermesAudioAuthError, HermesAudioError
from custom_components.hermes_conversation.const import (
    CONF_API_KEY, CONF_AUDIO_TOKEN, CONF_AUDIO_URL, CONF_URL, DOMAIN,
)
from custom_components.hermes_conversation.stt import HermesSTT
from custom_components.hermes_conversation.tts import HermesTTS

from .common import MODELS, URL

AUDIO_URL = "http://10.0.1.2:30433"
AUDIO_TOKEN = "test-audio-token"
CLIENT = "custom_components.hermes_conversation.config_flow.HermesAudioClient.async_validate"


async def test_audio_is_opt_in(hass, setup_entry):
    assert setup_entry.runtime_data.audio_client is None
    assert not hass.states.async_entity_ids("stt")
    assert not hass.states.async_entity_ids("tts")


async def test_enable_audio_and_disable_again(hass, setup_entry, aioclient_mock):
    aioclient_mock.get(MODELS, json={"data": []})
    result = await setup_entry.start_reconfigure_flow(hass)
    with patch(CLIENT, new_callable=AsyncMock) as validate:
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_URL: URL, CONF_AUDIO_URL: AUDIO_URL, CONF_AUDIO_TOKEN: AUDIO_TOKEN},
        )
        validate.assert_awaited_once()
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert setup_entry.data[CONF_API_KEY] == "secret"
    assert setup_entry.runtime_data.audio_client is not None
    assert hass.states.async_entity_ids("stt")
    assert hass.states.async_entity_ids("tts")

    # Clearing the audio URL removes stored credentials and unloads audio entities.
    result = await setup_entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_URL: URL}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert not setup_entry.data[CONF_AUDIO_TOKEN]
    assert setup_entry.runtime_data.audio_client is None


async def test_bad_audio_credentials_dont_change_working_entry(hass, setup_entry, aioclient_mock):
    aioclient_mock.get(MODELS, json={"data": []})
    result = await setup_entry.start_reconfigure_flow(hass)
    with patch(CLIENT, side_effect=HermesAudioAuthError("rejected")):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_URL: URL, CONF_AUDIO_URL: AUDIO_URL, CONF_AUDIO_TOKEN: AUDIO_TOKEN},
        )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_AUDIO_TOKEN: "invalid_audio_auth"}
    assert CONF_AUDIO_TOKEN not in setup_entry.data


async def test_new_entry_rejects_missing_audio_token(hass, aioclient_mock):
    aioclient_mock.get(MODELS, json={"data": []})
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_URL: URL, CONF_API_KEY: "secret", CONF_AUDIO_URL: AUDIO_URL},
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_AUDIO_TOKEN: "audio_token_required"}


async def test_stt_and_tts_entity_contracts(mock_entry):
    client = AsyncMock()
    client.async_transcribe.return_value = "hello"
    client.async_synthesize.return_value = ("mp3", b"audio")
    provider = HermesSTT(mock_entry, client)

    async def chunks():
        yield b"\x00\x01"
        yield b"\x02\x03"

    metadata = stt.SpeechMetadata(
        language="en",
        format=stt.AudioFormats.WAV,
        codec=stt.AudioCodecs.PCM,
        bit_rate=stt.AudioBitRates.BITRATE_16,
        sample_rate=stt.AudioSampleRates.SAMPLERATE_16000,
        channel=stt.AudioChannels.CHANNEL_MONO,
    )
    result = await provider.async_process_audio_stream(metadata, chunks())
    assert result.result is stt.SpeechResultState.SUCCESS
    assert result.text == "hello"
    client.async_transcribe.assert_awaited_once_with(b"\x00\x01\x02\x03")
    tts = HermesTTS(mock_entry, client)
    assert await tts.async_get_tts_audio("hello", "en", {}) == ("mp3", b"audio")
    client.async_synthesize.side_effect = HermesAudioError("provider failed")
    assert await tts.async_get_tts_audio("hello", "en", {}) == (None, None)
    client.async_transcribe.side_effect = HermesAudioError("provider failed")
    result = await provider.async_process_audio_stream(metadata, chunks())
    assert result.result is stt.SpeechResultState.ERROR

async def test_audio_url_change_requires_explicit_token(hass, setup_entry, aioclient_mock):
    aioclient_mock.get(MODELS, json={"data": []})
    hass.config_entries.async_update_entry(
        setup_entry, data={**setup_entry.data, CONF_AUDIO_URL: AUDIO_URL, CONF_AUDIO_TOKEN: AUDIO_TOKEN}
    )
    result = await setup_entry.start_reconfigure_flow(hass)
    with patch(CLIENT, new_callable=AsyncMock) as validate:
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_URL: URL, CONF_AUDIO_URL: "http://other.local:30433"}
        )
        validate.assert_not_awaited()
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_AUDIO_TOKEN: "audio_token_required"}
    assert setup_entry.data[CONF_AUDIO_TOKEN] == AUDIO_TOKEN
