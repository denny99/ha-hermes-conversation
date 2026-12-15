"""HA-seitige Tests: Config-Flow und Conversation-Entity gegen einen gefälschten Hermes-Client.

Ausführen (HA 2026.9.3 braucht Python 3.14):
    cd hermes/ha-integration
    uv run --python 3.14 --with pytest-homeassistant-custom-component==0.13.366 \
        --with gazetteer-matcher==1.1.0 --with hassil==3.12.1 --with home-assistant-intents==2026.8.28 \
        pytest -q tests_ha -p no:cacheprovider
(Die Requirements von `conversation` installiert pytest-homeassistant-custom-component nicht mit.)
"""

import asyncio
from unittest.mock import patch

import pytest
from homeassistant import config_entries
from homeassistant.components import conversation, persistent_notification
from homeassistant.const import CONF_API_KEY, CONF_URL
from homeassistant.core import Context, HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import area_registry as ar, device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from custom_components.hermes_conversation.const import (
    CONF_HANDOFF,
    CONF_NOTIFY_SERVICE,
    CONF_REASONING_EFFORT,
    CONF_TIMEOUT,
    DEFAULT_HANDOFF,
    DEFAULT_NOTIFY_SERVICE,
    DOMAIN,
    FILLER_SPEECH,
    HANDOFF_SPEECH,
    STORY_FILLER_SPEECH,
    TEXT_INSTRUCTIONS,
    VOICE_INSTRUCTIONS,
)
from custom_components.hermes_conversation.hermes_client import (
    HermesAuthError,
    HermesConnectionError,
)

CLIENT = "custom_components.hermes_conversation.hermes_client.HermesClient"
CONVERSATION = "custom_components.hermes_conversation.conversation"
# assist_pipeline/pipeline.py (HA 2026.9); der Import zöge die ganze TTS-Kette in die Tests.
STREAM_RESPONSE_CHARS = 60
AGENT = "conversation.hermes"


def fake_stream(*chunks, error=None, sink=None, pause_before=None):
    """pause_before: {index: Sekunden} — Pause vor dem Chunk mit diesem Index (simuliert stille Werkzeugarbeit)."""

    async def stream_reply(self, payload):
        if sink is not None:
            sink.append(payload)
        for i, chunk in enumerate(chunks):
            if pause_before and i in pause_before:
                await asyncio.sleep(pause_before[i])
            yield chunk
        if error is not None:
            raise error

    return stream_reply


@pytest.fixture
async def entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN, title="Hermes", data={CONF_URL: "http://hermes:8642", CONF_API_KEY: "k"}
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


@pytest.fixture
def satellite(hass: HomeAssistant, entry) -> str:
    """Ein Sprachgerät — nur Anfragen mit device_id gelten als Sprache."""
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("test", "voice")}, name="Voice PE"
    )
    return device.id


# --- Config-Flow ---------------------------------------------------------------------------


async def test_config_flow_creates_entry(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.FORM

    with patch(f"{CLIENT}.validate", return_value=None):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_URL: "http://hermes:8642/", CONF_API_KEY: "secret"}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_URL: "http://hermes:8642", CONF_API_KEY: "secret"}


@pytest.mark.parametrize(
    ("error", "code"),
    [(HermesAuthError("x"), "invalid_auth"), (HermesConnectionError("x"), "cannot_connect")],
)
async def test_config_flow_reports_errors(hass: HomeAssistant, error, code) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    with patch(f"{CLIENT}.validate", side_effect=error):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_URL: "http://h:8642", CONF_API_KEY: "bad"}
        )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": code}


async def test_options_offer_notify_services(hass: HomeAssistant, entry) -> None:
    async_mock_service(hass, "notify", "phones")
    async_mock_service(hass, "notify", "send_message")
    result = await hass.config_entries.options.async_init(entry.entry_id)
    schema = {str(key): value for key, value in result["data_schema"].schema.items()}
    assert schema[CONF_NOTIFY_SERVICE].config["options"] == ["phones"]

    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_REASONING_EFFORT: "low", CONF_HANDOFF: 15, CONF_NOTIFY_SERVICE: "phones", CONF_TIMEOUT: 600},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_NOTIFY_SERVICE] == "phones"


# --- Conversation ---------------------------------------------------------------------------


async def test_agent_streams_hermes_reply_into_speech(hass: HomeAssistant, entry, satellite) -> None:
    sent: list[dict] = []
    with patch(f"{CLIENT}.stream_reply", fake_stream("Im Wohnzimmer ", "sind es 21 Grad.", sink=sent)):
        result = await conversation.async_converse(
            hass, "Wie warm ist es?", None, Context(), agent_id=AGENT, device_id=satellite
        )

    assert result.response.speech["plain"]["speech"] == "Im Wohnzimmer sind es 21 Grad."
    assert result.continue_conversation is False
    payload = sent[0]
    assert payload["input"] == "Wie warm ist es?"
    assert payload["conversation"] == f"ha-{result.conversation_id}"
    assert payload["stream"] is True
    notify = entry.options.get(CONF_NOTIFY_SERVICE, DEFAULT_NOTIFY_SERVICE)
    assert payload["instructions"].startswith(VOICE_INSTRUCTIONS.replace("<NOTIFY>", notify))
    assert f"notify.{notify}" in payload["instructions"]


async def test_voice_requests_use_configured_effort(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_URL: "http://hermes:8642", CONF_API_KEY: "k"},
        options={CONF_REASONING_EFFORT: "high"},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    sent: list[dict] = []
    with patch(f"{CLIENT}.stream_reply", fake_stream("Ok.", sink=sent)):
        await conversation.async_converse(hass, "Hallo", None, Context(), agent_id=AGENT)
    assert sent[0]["model_options"] == {"reasoning_effort": "high"}


async def test_voice_effort_defaults_to_low(hass: HomeAssistant, entry) -> None:
    sent: list[dict] = []
    with patch(f"{CLIENT}.stream_reply", fake_stream("Ok.", sink=sent)):
        await conversation.async_converse(hass, "Hallo", None, Context(), agent_id=AGENT)
    assert sent[0]["model_options"] == {"reasoning_effort": "low"}


async def test_follow_up_reuses_hermes_conversation(hass: HomeAssistant, entry) -> None:
    sent: list[dict] = []
    with patch(f"{CLIENT}.stream_reply", fake_stream("Welcher Raum?", sink=sent)):
        first = await conversation.async_converse(hass, "Mach das Licht an", None, Context(), agent_id=AGENT)
        await conversation.async_converse(hass, "Küche", first.conversation_id, Context(), agent_id=AGENT)

    assert first.continue_conversation is True  # Rückfrage hält das Mikro offen
    assert sent[0]["conversation"] == sent[1]["conversation"]


async def test_leading_blank_lines_are_not_spoken(hass: HomeAssistant, entry) -> None:
    with patch(f"{CLIENT}.stream_reply", fake_stream("\n\n", "  Die Sonne ", "ist unter.")):
        result = await conversation.async_converse(hass, "Sonne?", None, Context(), agent_id=AGENT)
    assert result.response.speech["plain"]["speech"] == "Die Sonne ist unter."


async def test_agent_speaks_error_instead_of_raising(hass: HomeAssistant, entry) -> None:
    with patch(f"{CLIENT}.stream_reply", fake_stream(error=HermesConnectionError("refused"))):
        result = await conversation.async_converse(hass, "Hallo", None, Context(), agent_id=AGENT)

    assert result.response.speech["plain"]["speech"] == HermesConnectionError.speech


async def test_agent_appends_error_after_partial_reply(hass: HomeAssistant, entry) -> None:
    with patch(f"{CLIENT}.stream_reply", fake_stream("Ich schaue nach.", error=HermesConnectionError("x"))):
        result = await conversation.async_converse(hass, "Hallo", None, Context(), agent_id=AGENT)

    assert result.response.speech["plain"]["speech"] == f"Ich schaue nach. {HermesConnectionError.speech}"


async def test_agent_handles_empty_reply(hass: HomeAssistant, entry) -> None:
    with patch(f"{CLIENT}.stream_reply", fake_stream()):
        result = await conversation.async_converse(hass, "Hallo", None, Context(), agent_id=AGENT)

    assert result.response.speech["plain"]["speech"] == "Darauf habe ich keine Antwort bekommen."


async def test_instructions_name_the_satellite_area(hass: HomeAssistant, entry) -> None:
    area = ar.async_get(hass).async_create("Küche")
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("test", "satellite")}, name="Voice PE"
    )
    dr.async_get(hass).async_update_device(device.id, area_id=area.id)

    sent: list[dict] = []
    with patch(f"{CLIENT}.stream_reply", fake_stream("Erledigt.", sink=sent)):
        await conversation.async_converse(
            hass, "Mach hier das Licht an", None, Context(), agent_id=AGENT, device_id=device.id
        )

    assert "„Küche“" in sent[0]["instructions"]


async def test_entity_supports_control_and_streaming(hass: HomeAssistant, entry) -> None:
    state = hass.states.get(AGENT)
    assert state is not None
    assert state.attributes["supported_features"] == conversation.ConversationEntityFeature.CONTROL


# --- Lange Läufe: Übergabe aufs Handy -------------------------------------------------------


@pytest.fixture
async def fast_handoff_entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Hermes",
        data={CONF_URL: "http://hermes:8642", CONF_API_KEY: "k"},
        options={CONF_HANDOFF: 0.2, CONF_NOTIFY_SERVICE: "phones"},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _voice_device(hass: HomeAssistant, entry) -> str:
    return dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("test", "voice")}, name="Voice PE"
    ).id


async def test_long_run_is_handed_off_to_phone(hass: HomeAssistant, fast_handoff_entry) -> None:
    sent = async_mock_service(hass, "notify", "phones")
    stream = fake_stream("Ich schaue nach. ", "Drei Speicher passen <gut>.", pause_before={1: 0.6})
    with patch(f"{CLIENT}.stream_reply", stream):
        result = await conversation.async_converse(
            hass, "Recherchier Speicher", None, Context(), agent_id=AGENT,
            device_id=_voice_device(hass, fast_handoff_entry),
        )
        assert result.response.speech["plain"]["speech"] == f"Ich schaue nach. {HANDOFF_SPEECH}"
        assert result.continue_conversation is False
        assert sent == []  # Ergebnis kommt erst, wenn Hermes fertig ist
        await asyncio.sleep(0.8)
        await hass.async_block_till_done()

    assert len(sent) == 1
    data = sent[0].data
    assert "entity_id" not in data
    assert data["title"] == "Hermes"
    assert data["message"] == "Ich schaue nach. Drei Speicher passen <gut>."  # Klartext, kein HTML-Escaping

    # Ein weggewischter Push wäre verloren, deshalb bleibt das Ergebnis auch in der Glocke.
    notes = list(persistent_notification._async_get_or_create_notifications(hass).values())
    assert len(notes) == 1
    assert notes[0]["title"] == "Hermes"
    assert notes[0]["message"] == "Ich schaue nach. Drei Speicher passen <gut>."
    assert notes[0]["notification_id"].startswith("hermes_")


async def test_each_handoff_gets_its_own_bell_entry(hass: HomeAssistant, fast_handoff_entry) -> None:
    async_mock_service(hass, "notify", "phones")
    device_id = _voice_device(hass, fast_handoff_entry)
    for frage in ("Recherchier A", "Recherchier B"):
        with patch(f"{CLIENT}.stream_reply", fake_stream(f"{frage} fertig.", pause_before={0: 0.4})):
            await conversation.async_converse(hass, frage, None, Context(), agent_id=AGENT, device_id=device_id)
            await asyncio.sleep(0.5)
            await hass.async_block_till_done()

    notes = persistent_notification._async_get_or_create_notifications(hass)
    assert sorted(n["message"] for n in notes.values()) == ["Recherchier A fertig.", "Recherchier B fertig."]


def test_filler_is_long_enough_to_start_streaming_tts() -> None:
    # HA spricht gestreamten Text erst ab STREAM_RESPONSE_CHARS Zeichen; ein kürzerer Füllsatz bliebe
    # bis zur eigentlichen Antwort im Puffer und wäre nutzlos.
    assert len(FILLER_SPEECH) > STREAM_RESPONSE_CHARS


async def test_silent_start_speaks_filler_then_answer(hass: HomeAssistant, satellite) -> None:
    sent = async_mock_service(hass, "notify", "phones")
    with (
        patch(f"{CONVERSATION}.FILLER_SECONDS", 0.1),
        patch(f"{CLIENT}.stream_reply", fake_stream("\n\nEs sind 21 Grad.", pause_before={0: 0.3})),
    ):
        result = await conversation.async_converse(
            hass, "Wie warm ist es?", None, Context(), agent_id=AGENT, device_id=satellite
        )
        await hass.async_block_till_done()

    assert result.response.speech["plain"]["speech"] == f"{FILLER_SPEECH} Es sind 21 Grad."
    assert sent == []


async def test_text_requests_get_no_filler(hass: HomeAssistant, entry) -> None:
    with (
        patch(f"{CONVERSATION}.FILLER_SECONDS", 0.1),
        patch(f"{CLIENT}.stream_reply", fake_stream("[1] Obst", pause_before={0: 0.3})),
    ):
        result = await conversation.async_converse(hass, "Sortier", None, Context(), agent_id=AGENT)
    assert result.response.speech["plain"]["speech"] == "[1] Obst"


@pytest.mark.parametrize(("stored", "expected"), [(15, DEFAULT_HANDOFF), (25, 25)])
async def test_migration_lifts_old_default_handoff(hass: HomeAssistant, stored, expected) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Hermes",
        data={CONF_URL: "http://hermes:8642", CONF_API_KEY: "k"},
        options={CONF_HANDOFF: stored, CONF_NOTIFY_SERVICE: "phones"},
        version=1,
        minor_version=1,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.options[CONF_HANDOFF] == expected
    assert entry.options[CONF_NOTIFY_SERVICE] == "phones"
    assert entry.minor_version == 3


async def test_failed_background_run_is_reported_on_phone(hass: HomeAssistant, fast_handoff_entry) -> None:
    sent = async_mock_service(hass, "notify", "phones")
    stream = fake_stream("Moment. ", error=HermesConnectionError("weg"), pause_before={0: 0.4})
    with patch(f"{CLIENT}.stream_reply", stream):
        result = await conversation.async_converse(
            hass, "Recherchier was", None, Context(), agent_id=AGENT,
            device_id=_voice_device(hass, fast_handoff_entry),
        )
        assert result.response.speech["plain"]["speech"] == HANDOFF_SPEECH
        await asyncio.sleep(0.6)
        await hass.async_block_till_done()

    assert len(sent) == 1
    assert HermesConnectionError.speech in sent[0].data["message"]


async def test_quick_reply_sends_nothing_to_phone(hass: HomeAssistant, fast_handoff_entry) -> None:
    sent = async_mock_service(hass, "notify", "phones")
    with patch(f"{CLIENT}.stream_reply", fake_stream("Licht ist an.")):
        await conversation.async_converse(hass, "Licht an", None, Context(), agent_id=AGENT)
        await hass.async_block_till_done()
    assert sent == []


# --- Textmodus: Automationen, conversation.process, Text-Chat ------------------------------


async def test_requests_without_device_get_text_instructions(hass: HomeAssistant, entry) -> None:
    sent: list[dict] = []
    with patch(f"{CLIENT}.stream_reply", fake_stream("[1] Obst", sink=sent)):
        await conversation.async_converse(hass, "Sortier: 1. Apfel", None, Context(), agent_id=AGENT)
    assert sent[0]["instructions"].startswith(TEXT_INSTRUCTIONS)
    assert VOICE_INSTRUCTIONS.split("<NOTIFY>")[0] not in sent[0]["instructions"]


async def test_text_requests_are_never_handed_off(hass: HomeAssistant, fast_handoff_entry) -> None:
    sent = async_mock_service(hass, "notify", "phones")
    stream = fake_stream("[1] Obst\n", "[2] Getränke", pause_before={0: 0.5})
    with patch(f"{CLIENT}.stream_reply", stream):
        result = await conversation.async_converse(hass, "Sortier", None, Context(), agent_id=AGENT)
        await hass.async_block_till_done()
    assert result.response.speech["plain"]["speech"] == "[1] Obst\n[2] Getränke"
    assert sent == []


# --- Denkaufwand und Geschichten -------------------------------------------------------------


async def test_simple_command_uses_low_effort(hass: HomeAssistant, entry, satellite) -> None:
    sent: list[dict] = []
    with patch(f"{CLIENT}.stream_reply", fake_stream("Steht drauf.", sink=sent)):
        await conversation.async_converse(
            hass, "Setz Milch auf die Einkaufsliste", None, Context(), agent_id=AGENT, device_id=satellite
        )
    assert sent[0]["model_options"] == {"reasoning_effort": "low"}


async def test_research_gets_at_least_medium(hass: HomeAssistant, entry, satellite) -> None:
    sent: list[dict] = []
    with patch(f"{CLIENT}.stream_reply", fake_stream("Weil.", sink=sent)):
        await conversation.async_converse(
            hass, "Warum ist der Akku leer?", None, Context(), agent_id=AGENT, device_id=satellite
        )
    assert sent[0]["model_options"] == {"reasoning_effort": "medium"}


async def test_story_gets_high_effort_its_own_filler_and_no_handoff(
    hass: HomeAssistant, fast_handoff_entry
) -> None:
    """Eine Geschichte schweigt auf "high" länger — sie wird trotzdem vorgelesen, nicht aufs Handy geschickt."""
    sent_payloads: list[dict] = []
    phone = async_mock_service(hass, "notify", "phones")
    stream = fake_stream("Es war einmal ein Fuchs.", sink=sent_payloads, pause_before={0: 0.5})
    with (
        patch(f"{CONVERSATION}.FILLER_SECONDS", 0.1),
        patch(f"{CLIENT}.stream_reply", stream),
    ):
        result = await conversation.async_converse(
            hass, "Erzähl den Kindern eine Geschichte", None, Context(), agent_id=AGENT,
            device_id=_voice_device(hass, fast_handoff_entry),
        )
        await hass.async_block_till_done()

    assert sent_payloads[0]["model_options"] == {"reasoning_effort": "high"}
    # fast_handoff_entry übergibt nach 0,2 s Schweigen — eine Geschichte nicht.
    assert result.response.speech["plain"]["speech"] == f"{STORY_FILLER_SPEECH} Es war einmal ein Fuchs."
    assert phone == []


def test_story_filler_is_long_enough_to_start_streaming_tts() -> None:
    assert len(STORY_FILLER_SPEECH) > STREAM_RESPONSE_CHARS


async def test_migration_turns_medium_into_low(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Hermes",
        data={CONF_URL: "http://hermes:8642", CONF_API_KEY: "k"},
        options={CONF_REASONING_EFFORT: "medium", CONF_HANDOFF: 45},
        version=1,
        minor_version=2,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.options[CONF_REASONING_EFFORT] == "low"
    assert entry.options[CONF_HANDOFF] == 45
    assert entry.minor_version == 3
