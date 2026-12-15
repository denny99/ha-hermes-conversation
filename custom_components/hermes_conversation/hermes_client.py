"""HTTP/SSE-Client für die OpenAI-kompatible Responses-API von Hermes Agent.

Bewusst ohne Home-Assistant-Importe, damit er isoliert testbar ist (tests/test_hermes_client.py).
Hermes-Doku: https://hermes-agent.nousresearch.com/docs/user-guide/features/api-server
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterable, AsyncIterator
from typing import Any

import aiohttp

MODEL_NAME = "hermes"
# Bewusst KEIN `X-Hermes-Session-Key`: Seit Hermes v0.22 benennt der Header das Gespräch, nicht nur den
# Memory-Bereich. Ein fester Wert hängte jede HA-Anfrage an EINE Session an (bis ~115k Tokens Verlauf, langsam und
# im teuren Preisband). Ohne Header startet jedes HA-Gespräch eine frische Session; Folgefragen knüpfen über
# `conversation` an, das Langzeit-Memory (MEMORY.md/USER.md) ist davon unabhängig.


class HermesError(Exception):
    """Fehler beim Gespräch mit Hermes; `speech` ist die Antwort, die der Satellit spricht."""

    speech = "Bei Hermes ist ein Fehler aufgetreten."


class HermesAuthError(HermesError):
    speech = "Der API-Schlüssel für Hermes stimmt nicht."


class HermesBusyError(HermesError):
    speech = "Hermes ist gerade beschäftigt, versuch es gleich noch mal."


class HermesConnectionError(HermesError):
    speech = "Hermes ist gerade nicht erreichbar."


class HermesTimeoutError(HermesError):
    speech = "Das hat zu lange gedauert. Frag mich gern noch mal kürzer."


def build_payload(
    text: str,
    conversation_id: str | None,
    instructions: str,
    reasoning_effort: str | None = None,
) -> dict[str, Any]:
    """Request-Body für POST /v1/responses.

    `conversation` lässt Hermes automatisch an die letzte Antwort dieses HA-Gesprächs anknüpfen,
    so funktionieren Folgefragen ohne dass HA die History mitschickt. `reasoning_effort` überschreibt
    Hermes' globalen `agent.reasoning_effort` nur für diese Anfrage (Sprache schnell, sonst gründlich).
    """
    payload: dict[str, Any] = {
        "model": MODEL_NAME,
        "input": text,
        "instructions": instructions,
        "stream": True,
    }
    if conversation_id:
        payload["conversation"] = f"ha-{conversation_id}"
    if reasoning_effort:
        payload["model_options"] = {"reasoning_effort": reasoning_effort}
    return payload


async def iter_sse_events(chunks: AsyncIterable[bytes]) -> AsyncIterator[dict[str, Any]]:
    """Zerlegt einen SSE-Bytestrom in JSON-Events.

    Kommentarzeilen (`: keepalive`) und `[DONE]` werden übersprungen. Fehlt `type` im JSON,
    wird der `event:`-Name eingesetzt.
    """
    buffer = ""
    async for chunk in chunks:
        buffer += chunk.decode("utf-8", errors="replace").replace("\r\n", "\n")
        while "\n\n" in buffer:
            block, buffer = buffer.split("\n\n", 1)
            event = _parse_block(block)
            if event is not None:
                yield event
    if buffer.strip():
        event = _parse_block(buffer)
        if event is not None:
            yield event


def _parse_block(block: str) -> dict[str, Any] | None:
    event_name: str | None = None
    data_lines: list[str] = []
    for line in block.split("\n"):
        if not line or line.startswith(":"):
            continue
        field, _, value = line.partition(":")
        value = value.removeprefix(" ")
        if field == "event":
            event_name = value
        elif field == "data":
            data_lines.append(value)
    if not data_lines:
        return None
    data = "\n".join(data_lines)
    if data.strip() == "[DONE]":
        return None
    try:
        parsed = json.loads(data)
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict):
        return None
    if "type" not in parsed and event_name:
        parsed["type"] = event_name
    return parsed


async def text_deltas(events: AsyncIterable[dict[str, Any]]) -> AsyncIterator[str]:
    """Liefert nur den gesprochenen Text aus den Responses-Events."""
    streamed = False
    async for event in events:
        kind = event.get("type")
        if kind == "response.output_text.delta":
            if delta := event.get("delta"):
                streamed = True
                yield delta
        elif kind == "response.completed":
            if not streamed:
                if text := _output_text(event.get("response") or {}):
                    yield text
            return
        elif kind in ("response.failed", "response.incomplete", "error"):
            raise HermesError(_error_message(event))


def _output_text(response: dict[str, Any]) -> str:
    parts: list[str] = []
    for item in response.get("output") or []:
        if item.get("type") != "message":
            continue
        for content in item.get("content") or []:
            if content.get("type") == "output_text" and content.get("text"):
                parts.append(content["text"])
    return "".join(parts)


def _error_message(event: dict[str, Any]) -> str:
    error = (event.get("response") or {}).get("error") or event.get("error") or {}
    if isinstance(error, dict) and error.get("message"):
        return str(error["message"])
    return str(event.get("message") or event.get("type") or "unbekannter Fehler")


_END = object()


class Filler(str):
    """Überbrückungssatz, den der Vordergrund spricht, solange Hermes noch nichts gesagt hat."""


class ReplyRelay:
    """Liest einen Antwortstrom in einer eigenen Task und lässt den Vordergrund (die Sprache) früher aussteigen.

    Der Vordergrund bekommt Text, bis Hermes `idle_handoff` Sekunden lang nichts schickt (er arbeitet
    still an Werkzeugen, typisch für Recherchen) oder `max_foreground` Sekunden insgesamt vergangen sind.
    Danach ist `handed_off` gesetzt, der Lauf geht aber weiter — die HTTP-Verbindung bleibt offen, Hermes
    wird nicht abgebrochen — und `result()` liefert am Ende den vollständigen Text.

    `filler` = (Sekunden, Satz): Schweigt Hermes zu Beginn so lange, liefert der Vordergrund einmal den Satz
    als `Filler`. Er zählt nicht zum Ergebnis und setzt die Übergabe-Uhr nicht zurück.

    `start_task` ist austauschbar, damit Home Assistant die Task über `async_create_background_task` verwaltet.
    """

    def __init__(
        self,
        source: AsyncIterable[str],
        *,
        idle_handoff: float,
        max_foreground: float,
        filler: tuple[float, str] | None = None,
        start_task: Any = None,
    ) -> None:
        self._idle_handoff = idle_handoff
        self._max_foreground = max_foreground
        self._filler = filler
        self._queue: asyncio.Queue[object] = asyncio.Queue()
        self._parts: list[str] = []
        self._error: HermesError | None = None
        self.handed_off = False
        self._task = (start_task or asyncio.ensure_future)(self._pump(source))

    async def _pump(self, source: AsyncIterable[str]) -> None:
        try:
            async for text in source:
                self._parts.append(text)
                self._queue.put_nowait(text)
        except HermesError as err:
            self._error = err
        finally:
            self._queue.put_nowait(_END)

    async def foreground(self) -> AsyncIterator[str]:
        loop = asyncio.get_running_loop()
        start = last_text = loop.time()
        deadline = start + self._max_foreground
        filler = self._filler
        while True:
            now = loop.time()
            wait = min(last_text + self._idle_handoff, deadline) - now
            if wait <= 0:
                self.handed_off = True
                return
            filler_at = start + filler[0] if filler else None
            try:
                item = await asyncio.wait_for(
                    self._queue.get(), wait if filler_at is None else max(0, min(wait, filler_at - now))
                )
            except TimeoutError:
                if filler is not None and loop.time() >= filler_at:
                    yield Filler(filler[1])
                    filler = None
                    continue
                self.handed_off = True
                return
            filler = None
            last_text = loop.time()
            if item is _END:
                if self._error is not None:
                    raise self._error
                return
            yield item  # type: ignore[misc]

    async def result(self) -> str:
        """Vollständiger Text des Laufs; wirft den HermesError, falls der Lauf gescheitert ist."""
        await asyncio.shield(self._task)
        if self._error is not None:
            raise self._error
        return "".join(self._parts)


class HermesClient:
    """Dünner Wrapper um eine aiohttp-Session (in HA: async_get_clientsession)."""

    def __init__(self, session: aiohttp.ClientSession, base_url: str, api_key: str, timeout: float) -> None:
        self._session = session
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._timeout = timeout

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._api_key}",
            "Accept": "text/event-stream",
        }

    async def stream_reply(self, payload: dict[str, Any]) -> AsyncIterator[str]:
        """POST /v1/responses mit stream=true; liefert Text-Deltas, mappt Fehler auf HermesError."""
        # total begrenzt den ganzen Lauf; sock_read greift, wenn Hermes > 30 s nichts schickt
        # (Hermes sendet alle 10 s ein Keepalive, solange der Agent arbeitet).
        timeout = aiohttp.ClientTimeout(total=self._timeout, sock_connect=10, sock_read=min(self._timeout, 30))
        try:
            async with self._session.post(
                f"{self._base_url}/v1/responses",
                json=payload,
                headers=self._headers(),
                timeout=timeout,
            ) as resp:
                if resp.status == 401:
                    raise HermesAuthError(await _body_snippet(resp))
                if resp.status == 429:
                    raise HermesBusyError(await _body_snippet(resp))
                if resp.status >= 400:
                    raise HermesError(f"HTTP {resp.status}: {await _body_snippet(resp)}")
                async for delta in text_deltas(iter_sse_events(resp.content.iter_any())):
                    yield delta
        except HermesError:
            raise
        except (TimeoutError, asyncio.TimeoutError) as err:
            raise HermesTimeoutError(str(err) or "timeout") from err
        except aiohttp.ClientConnectionError as err:
            raise HermesConnectionError(str(err)) from err
        except aiohttp.ClientError as err:
            raise HermesError(str(err)) from err

    async def validate(self) -> None:
        """GET /v1/models mit Key — prüft im Config-Flow Erreichbarkeit und API-Key."""
        try:
            async with self._session.get(
                f"{self._base_url}/v1/models",
                headers={"Authorization": f"Bearer {self._api_key}"},
                timeout=aiohttp.ClientTimeout(total=10),
            ) as resp:
                if resp.status == 401:
                    raise HermesAuthError(await _body_snippet(resp))
                if resp.status >= 400:
                    raise HermesError(f"HTTP {resp.status}: {await _body_snippet(resp)}")
        except HermesError:
            raise
        except (TimeoutError, asyncio.TimeoutError) as err:
            raise HermesConnectionError(str(err) or "timeout") from err
        except aiohttp.ClientError as err:
            raise HermesConnectionError(str(err)) from err


async def _body_snippet(resp: aiohttp.ClientResponse) -> str:
    try:
        return (await resp.text())[:300]
    except aiohttp.ClientError:
        return ""
