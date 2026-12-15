"""Conversation-Entity: reicht Assist-Anfragen an Hermes weiter und streamt die Antwort in die TTS."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Literal

from homeassistant.components import conversation, persistent_notification
from homeassistant.const import MATCH_ALL
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar, device_registry as dr
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util.ulid import ulid_now

from . import HermesConfigEntry
from .const import (
    CONF_EXTRA_INSTRUCTIONS,
    CONF_HANDOFF,
    CONF_NOTIFY_SERVICE,
    CONF_REASONING_EFFORT,
    CONF_TIMEOUT,
    DEFAULT_HANDOFF,
    DEFAULT_NOTIFY_SERVICE,
    DEFAULT_REASONING_EFFORT,
    DEFAULT_TIMEOUT,
    DOMAIN,
    FILLER_SECONDS,
    FILLER_SPEECH,
    HANDOFF_SPEECH,
    LOGGER,
    STORY_FILLER_SPEECH,
    STORY_HANDOFF_SECONDS,
    STORY_MAX_SECONDS,
    TEXT_INSTRUCTIONS,
    VOICE_INSTRUCTIONS,
    VOICE_MAX_SECONDS,
)
from .effort import Kind, classify, effort_for
from .hermes_client import Filler, HermesClient, HermesError, ReplyRelay, build_payload

EMPTY_REPLY = "Darauf habe ich keine Antwort bekommen."


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HermesConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the Hermes conversation entity."""
    async_add_entities([HermesConversationEntity(entry)])


class HermesConversationEntity(conversation.ConversationEntity):
    """Hermes Agent als Assist-Agent.

    Die Hermes-Seite hält den Gesprächszustand (über `conversation`), die Tools und das Gedächtnis;
    hier wird nur Text hin- und gestreamter Text zurückgereicht.
    """

    _attr_has_entity_name = True
    _attr_name = None
    _attr_supports_streaming = True
    # Hermes kann das Haus steuern; nötig, damit die Pipeline „Befehle lokal bevorzugen“ anbietet.
    _attr_supported_features = conversation.ConversationEntityFeature.CONTROL

    def __init__(self, entry: HermesConfigEntry) -> None:
        self.entry = entry
        self._attr_unique_id = entry.entry_id
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name="Hermes",
            manufacturer="Nous Research",
            model="Hermes Agent",
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def supported_languages(self) -> list[str] | Literal["*"]:
        return MATCH_ALL

    async def _async_handle_message(
        self,
        user_input: conversation.ConversationInput,
        chat_log: conversation.ChatLog,
    ) -> conversation.ConversationResult:
        # Sprache nur, wenn ein Gerät spricht. Automationen und der Text-Chat haben kein Gerät —
        # sie bekommen Formattreue statt Sprechregeln und werden nie aufs Handy übergeben.
        voice = bool(user_input.device_id or user_input.satellite_id)
        kind = classify(user_input.text)
        effort = effort_for(kind, self.entry.options.get(CONF_REASONING_EFFORT, DEFAULT_REASONING_EFFORT))
        LOGGER.debug("Hermes-Anfrage als %s, Denkaufwand %s", kind.value, effort)
        payload = build_payload(
            user_input.text,
            chat_log.conversation_id,
            self._instructions(user_input, voice),
            effort,
        )
        async for _content in chat_log.async_add_delta_content_stream(
            self.entity_id, self._deltas(self.entry.runtime_data, payload, voice, kind)
        ):
            pass
        return conversation.async_get_result_from_chat_log(user_input, chat_log)

    async def _deltas(
        self, client: HermesClient, payload: dict, voice: bool, kind: Kind = Kind.SIMPLE
    ) -> AsyncIterator[dict]:
        """Übersetzt Hermes-Text in ChatLog-Deltas. Fehler werden gesprochen, nicht geworfen.

        Schweigt Hermes zu Beginn, überbrückt ein Satz (FILLER_SPEECH). Braucht er zu lange, steigt die
        Sprache aus (HANDOFF_SPEECH) und der Lauf geht im Hintergrund weiter; sein Ergebnis kommt dann als
        Push aufs Handy und in die Glocke (`_deliver_late`).
        """
        if voice and kind is Kind.STORY:
            # Eine Geschichte soll vorgelesen werden, nicht aufs Handy: länger Zeit zum Nachdenken und Erzählen.
            idle_handoff = max(self.entry.options.get(CONF_HANDOFF, DEFAULT_HANDOFF), STORY_HANDOFF_SECONDS)
            max_foreground = STORY_MAX_SECONDS
            filler = (FILLER_SECONDS, STORY_FILLER_SPEECH)
        elif voice:
            idle_handoff = self.entry.options.get(CONF_HANDOFF, DEFAULT_HANDOFF)
            max_foreground = VOICE_MAX_SECONDS
            filler = (FILLER_SECONDS, FILLER_SPEECH)
        else:
            # Ohne Sprachgerät wartet der Aufrufer bis zum Ende; die Laufzeitgrenze schützt trotzdem.
            idle_handoff = max_foreground = self.entry.options.get(CONF_TIMEOUT, DEFAULT_TIMEOUT)
            filler = None
        relay = ReplyRelay(
            client.stream_reply(payload),
            idle_handoff=idle_handoff,
            max_foreground=max_foreground,
            filler=filler,
            start_task=lambda coro: self.hass.async_create_background_task(coro, f"{DOMAIN}_reply"),
        )
        yield {"role": "assistant"}
        last = ""
        answered = False
        try:
            async for text in relay.foreground():
                if isinstance(text, Filler):
                    last = text
                    yield {"content": text}
                    continue
                if not answered:
                    # Hermes beginnt Antworten manchmal mit Leerzeilen — die soll die TTS nicht bekommen.
                    text = text.lstrip()
                    if not text:
                        continue
                    text = _after(last, text)
                    answered = True
                last = text
                yield {"content": text}
        except HermesError as err:
            LOGGER.warning("Hermes-Anfrage fehlgeschlagen (%s): %s", type(err).__name__, err)
            yield {"content": _after(last, err.speech)}
            return
        if relay.handed_off:
            yield {"content": _after(last, HANDOFF_SPEECH)}
            self.hass.async_create_background_task(self._deliver_late(relay), f"{DOMAIN}_deliver")
        elif not answered:
            yield {"content": _after(last, EMPTY_REPLY)}

    async def _deliver_late(self, relay: ReplyRelay) -> None:
        """Schickt das Ergebnis eines übergebenen Laufs als Push (Notify-Dienst, Klartext) und in die Glocke.

        Ein weggewischter Push ist weg; der Glocken-Eintrag bleibt, bis ihn jemand schließt. Jeder Lauf
        bekommt einen eigenen Eintrag.
        """
        try:
            message = await relay.result() or "Fertig."
        except HermesError as err:
            LOGGER.warning("Hermes-Lauf im Hintergrund fehlgeschlagen (%s): %s", type(err).__name__, err)
            message = f"Das hat leider nicht geklappt. {err.speech}"
        persistent_notification.async_create(
            self.hass, message, title="Hermes", notification_id=f"hermes_{ulid_now()}"
        )
        try:
            await self.hass.services.async_call(
                "notify",
                self.entry.options.get(CONF_NOTIFY_SERVICE, DEFAULT_NOTIFY_SERVICE),
                {"title": "Hermes", "message": message},
                blocking=True,
            )
        except Exception:
            LOGGER.exception("Hermes-Ergebnis konnte nicht aufs Handy zugestellt werden")

    def _instructions(self, user_input: conversation.ConversationInput, voice: bool) -> str:
        notify = self.entry.options.get(CONF_NOTIFY_SERVICE, DEFAULT_NOTIFY_SERVICE)
        parts = [(VOICE_INSTRUCTIONS if voice else TEXT_INSTRUCTIONS).replace("<NOTIFY>", notify)]
        if area := self._area_name(user_input.device_id):
            parts.append(
                f"Der Satellit, über den gesprochen wird, steht im Bereich „{area}“. "
                "„Hier“ oder „in diesem Raum“ meint diesen Bereich."
            )
        if extra := self.entry.options.get(CONF_EXTRA_INSTRUCTIONS):
            parts.append(extra)
        return "\n\n".join(parts)

    def _area_name(self, device_id: str | None) -> str | None:
        if not device_id:
            return None
        device = dr.async_get(self.hass).async_get(device_id)
        if device is None or device.area_id is None:
            return None
        area = ar.async_get(self.hass).async_get_area(device.area_id)
        return area.name if area else None


def _after(spoken: str, sentence: str) -> str:
    """Hängt einen Satz an bereits Gesprochenes, mit genau einem Leerzeichen dazwischen."""
    if not spoken or spoken[-1].isspace():
        return sentence
    return f" {sentence}"
