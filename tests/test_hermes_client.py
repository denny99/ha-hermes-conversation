"""Tests für den HA-unabhängigen Hermes-Client (SSE-Parsing, Request-Aufbau, Fehlerabbildung).

Ausführen:
    cd hermes/ha-integration
    uv run --with aiohttp --with pytest pytest -q
"""

import asyncio
import json

import pytest
from aiohttp import web

import hermes_client as hc


def run(coro):
    return asyncio.run(coro)


async def _aiter(items):
    for item in items:
        yield item


async def _collect(agen):
    return [x async for x in agen]


def _sse(event: str, data: dict) -> bytes:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n".encode()


# --- build_payload ---------------------------------------------------------------------------


def test_build_payload_chains_on_conversation_and_streams():
    payload = hc.build_payload("Wie warm ist es?", "abc123", "Sprich kurz.")
    assert payload == {
        "model": "hermes",
        "input": "Wie warm ist es?",
        "instructions": "Sprich kurz.",
        "conversation": "ha-abc123",
        "stream": True,
    }


def test_build_payload_sets_reasoning_effort_per_request():
    payload = hc.build_payload("Hallo", "c", "x", reasoning_effort="low")
    assert payload["model_options"] == {"reasoning_effort": "low"}


def test_build_payload_without_effort_leaves_hermes_default():
    assert "model_options" not in hc.build_payload("Hallo", "c", "x")


def test_build_payload_without_conversation_id_has_no_conversation():
    payload = hc.build_payload("Hallo", None, "x")
    assert "conversation" not in payload


# --- iter_sse_events ---------------------------------------------------------------------------


def test_sse_parses_events_across_chunk_boundaries():
    raw = _sse("response.output_text.delta", {"type": "response.output_text.delta", "delta": "Hal"})
    raw += _sse("response.output_text.delta", {"type": "response.output_text.delta", "delta": "lo"})
    chunks = [raw[:7], raw[7:40], raw[40:]]
    events = run(_collect(hc.iter_sse_events(_aiter(chunks))))
    assert [e["delta"] for e in events] == ["Hal", "lo"]


def test_sse_ignores_keepalive_comments_and_done_marker():
    chunks = [b": keepalive\n\n", _sse("x", {"type": "x"}), b"data: [DONE]\n\n"]
    events = run(_collect(hc.iter_sse_events(_aiter(chunks))))
    assert events == [{"type": "x"}]


def test_sse_uses_event_name_when_data_has_no_type():
    chunks = [b"event: response.completed\ndata: {\"response\": {}}\n\n"]
    events = run(_collect(hc.iter_sse_events(_aiter(chunks))))
    assert events == [{"type": "response.completed", "response": {}}]


def test_sse_handles_crlf_line_endings():
    chunks = [b"event: a\r\ndata: {\"type\": \"a\"}\r\n\r\n"]
    events = run(_collect(hc.iter_sse_events(_aiter(chunks))))
    assert events == [{"type": "a"}]


# --- text_deltas ---------------------------------------------------------------------------


def test_text_deltas_yields_only_output_text():
    events = [
        {"type": "response.created"},
        {"type": "response.output_text.delta", "delta": "Es sind "},
        {"type": "hermes.tool.progress", "tool": "ha_get_state"},
        {"type": "response.output_text.delta", "delta": "21 Grad."},
        {"type": "response.completed", "response": {"output": []}},
    ]
    assert run(_collect(hc.text_deltas(_aiter(events)))) == ["Es sind ", "21 Grad."]


def test_text_deltas_falls_back_to_completed_output_when_nothing_streamed():
    completed = {
        "type": "response.completed",
        "response": {
            "output": [
                {"type": "reasoning", "summary": []},
                {"type": "message", "content": [{"type": "output_text", "text": "Fertig."}]},
            ]
        },
    }
    assert run(_collect(hc.text_deltas(_aiter([completed])))) == ["Fertig."]


def test_text_deltas_raises_on_failed_response():
    failed = {"type": "response.failed", "response": {"error": {"message": "upstream 529"}}}
    with pytest.raises(hc.HermesError) as err:
        run(_collect(hc.text_deltas(_aiter([failed]))))
    assert "upstream 529" in str(err.value)


def test_text_deltas_raises_on_error_event():
    with pytest.raises(hc.HermesError):
        run(_collect(hc.text_deltas(_aiter([{"type": "error", "message": "boom"}]))))


# --- stream_reply gegen einen echten HTTP-Server ------------------------------------------------


async def _with_server(handler, fn):
    app = web.Application()
    app.router.add_post("/v1/responses", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        return await fn(f"http://127.0.0.1:{port}")
    finally:
        await runner.cleanup()


def test_stream_reply_sends_auth_without_session_key_and_streams_text():
    seen = {}

    async def handler(request):
        seen["auth"] = request.headers.get("Authorization")
        seen["session_key"] = request.headers.get("X-Hermes-Session-Key")
        seen["body"] = await request.json()
        resp = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await resp.prepare(request)
        await resp.write(_sse("response.output_text.delta", {"type": "response.output_text.delta", "delta": "Licht "}))
        await resp.write(b": keepalive\n\n")
        await resp.write(_sse("response.output_text.delta", {"type": "response.output_text.delta", "delta": "ist an."}))
        await resp.write(_sse("response.completed", {"type": "response.completed", "response": {}}))
        return resp

    async def scenario(url):
        import aiohttp

        async with aiohttp.ClientSession() as session:
            client = hc.HermesClient(session, url, "secret", timeout=5)
            return await _collect(client.stream_reply(hc.build_payload("Licht an", "c1", "kurz")))

    text = run(_with_server(handler, scenario))
    assert "".join(text) == "Licht ist an."
    assert seen["auth"] == "Bearer secret"
    # Ein fester Session-Key hängte jede HA-Anfrage an eine einzige, endlos wachsende Hermes-Session.
    assert seen["session_key"] is None
    assert seen["body"]["conversation"] == "ha-c1"


@pytest.mark.parametrize(
    ("status", "exc"),
    [(401, hc.HermesAuthError), (429, hc.HermesBusyError), (500, hc.HermesError)],
)
def test_stream_reply_maps_http_errors(status, exc):
    async def handler(request):
        return web.json_response({"error": {"message": "nope"}}, status=status)

    async def scenario(url):
        import aiohttp

        async with aiohttp.ClientSession() as session:
            client = hc.HermesClient(session, url, "k", timeout=5)
            return await _collect(client.stream_reply(hc.build_payload("x", None, "y")))

    with pytest.raises(exc):
        run(_with_server(handler, scenario))


def test_stream_reply_maps_connection_refused():
    async def scenario():
        import aiohttp

        async with aiohttp.ClientSession() as session:
            client = hc.HermesClient(session, "http://127.0.0.1:9", "k", timeout=2)
            return await _collect(client.stream_reply(hc.build_payload("x", None, "y")))

    with pytest.raises(hc.HermesConnectionError):
        run(scenario())


def test_stream_reply_maps_timeout():
    async def handler(request):
        await asyncio.sleep(3)
        return web.Response(text="late")

    async def scenario(url):
        import aiohttp

        async with aiohttp.ClientSession() as session:
            client = hc.HermesClient(session, url, "k", timeout=0.5)
            return await _collect(client.stream_reply(hc.build_payload("x", None, "y")))

    with pytest.raises(hc.HermesTimeoutError):
        run(_with_server(handler, scenario))


def test_error_classes_carry_german_speech():
    for cls in (hc.HermesError, hc.HermesAuthError, hc.HermesBusyError, hc.HermesConnectionError, hc.HermesTimeoutError):
        assert cls("x").speech


# --- validate (Config-Flow) -------------------------------------------------------------------


async def _with_models_server(status, fn):
    async def handler(request):
        if request.headers.get("Authorization") != "Bearer good":
            return web.json_response({"error": "unauthorized"}, status=401)
        return web.json_response({"data": [{"id": "hermes"}]}, status=status)

    app = web.Application()
    app.router.add_get("/v1/models", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        return await fn(f"http://127.0.0.1:{port}")
    finally:
        await runner.cleanup()


def _validate(key):
    async def scenario(url):
        import aiohttp

        async with aiohttp.ClientSession() as session:
            await hc.HermesClient(session, url, key, timeout=5).validate()
            return True

    return scenario


def test_validate_accepts_good_key():
    assert run(_with_models_server(200, _validate("good")))


def test_validate_rejects_bad_key():
    with pytest.raises(hc.HermesAuthError):
        run(_with_models_server(200, _validate("bad")))


def test_validate_reports_unreachable_host():
    async def scenario():
        import aiohttp

        async with aiohttp.ClientSession() as session:
            await hc.HermesClient(session, "http://127.0.0.1:9", "k", timeout=2).validate()

    with pytest.raises(hc.HermesConnectionError):
        run(scenario())


# --- ReplyRelay (Übergabe langer Läufe an den Hintergrund) -------------------------------------


async def _timed(items):
    """items: (pause_vor_dem_chunk, chunk) oder ("raise", Exception)."""
    for pause, chunk in items:
        if pause == "raise":
            raise chunk
        await asyncio.sleep(pause)
        yield chunk


def test_relay_passes_fast_reply_through_in_foreground():
    async def scenario():
        relay = hc.ReplyRelay(_timed([(0, "Es sind "), (0.01, "21 Grad.")]), idle_handoff=0.3, max_foreground=2)
        spoken = await _collect(relay.foreground())
        return spoken, relay.handed_off, await relay.result()

    spoken, handed_off, full = run(scenario())
    assert spoken == ["Es sind ", "21 Grad."]
    assert handed_off is False
    assert full == "Es sind 21 Grad."


def test_relay_hands_off_after_idle_gap_and_keeps_running():
    async def scenario():
        relay = hc.ReplyRelay(
            _timed([(0, "Ich recherchiere. "), (0.5, "Ergebnis: "), (0.05, "drei Speicher.")]),
            idle_handoff=0.2,
            max_foreground=5,
        )
        spoken = await _collect(relay.foreground())
        return spoken, relay.handed_off, await relay.result()

    spoken, handed_off, full = run(scenario())
    assert spoken == ["Ich recherchiere. "]
    assert handed_off is True
    assert full == "Ich recherchiere. Ergebnis: drei Speicher."  # Lauf wurde nicht abgebrochen


def test_relay_hands_off_after_total_foreground_cap_even_while_streaming():
    async def scenario():
        relay = hc.ReplyRelay(_timed([(0.1, f"{i} ") for i in range(10)]), idle_handoff=1, max_foreground=0.35)
        spoken = await _collect(relay.foreground())
        return spoken, relay.handed_off, await relay.result()

    spoken, handed_off, full = run(scenario())
    assert handed_off is True
    assert 1 <= len(spoken) < 10
    assert full == "".join(f"{i} " for i in range(10))


def test_relay_raises_error_in_foreground_before_handoff():
    async def scenario():
        relay = hc.ReplyRelay(_timed([(0, "Teil. "), ("raise", hc.HermesBusyError("x"))]), idle_handoff=1, max_foreground=2)
        return await _collect(relay.foreground())

    with pytest.raises(hc.HermesBusyError):
        run(scenario())


def test_relay_speaks_filler_once_while_hermes_is_silent():
    async def scenario():
        relay = hc.ReplyRelay(
            _timed([(0.3, "Es sind 21 Grad.")]), idle_handoff=1, max_foreground=2, filler=(0.1, "Moment. ")
        )
        spoken = await _collect(relay.foreground())
        return spoken, relay.handed_off, await relay.result()

    spoken, handed_off, full = run(scenario())
    assert spoken == ["Moment. ", "Es sind 21 Grad."]
    assert isinstance(spoken[0], hc.Filler)
    assert not isinstance(spoken[1], hc.Filler)
    assert handed_off is False
    assert full == "Es sind 21 Grad."  # der Füllsatz gehört nicht zum Ergebnis


def test_relay_skips_filler_when_reply_is_fast():
    async def scenario():
        relay = hc.ReplyRelay(
            _timed([(0, "Licht ist an."), (0.3, " Sonst noch was")]),
            idle_handoff=1,
            max_foreground=2,
            filler=(0.1, "Moment. "),
        )
        return await _collect(relay.foreground())

    assert run(scenario()) == ["Licht ist an.", " Sonst noch was"]


def test_relay_idle_handoff_counts_from_start_not_from_filler():
    async def scenario():
        relay = hc.ReplyRelay(
            _timed([(0.5, "spät")]), idle_handoff=0.3, max_foreground=2, filler=(0.1, "Moment. ")
        )
        spoken = await _collect(relay.foreground())
        return spoken, relay.handed_off

    spoken, handed_off = run(scenario())
    assert spoken == ["Moment. "]
    assert handed_off is True


def test_relay_reports_error_after_handoff_via_result():
    async def scenario():
        relay = hc.ReplyRelay(
            _timed([(0.4, "spät"), ("raise", hc.HermesError("kaputt"))]), idle_handoff=0.1, max_foreground=2
        )
        await _collect(relay.foreground())
        assert relay.handed_off
        return await relay.result()

    with pytest.raises(hc.HermesError):
        run(scenario())
