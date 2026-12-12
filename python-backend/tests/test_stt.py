import asyncio

import pytest
from fakes.fake_stt_server import GOOD_KEY, FakeSttServer

from meetily_backend import stt
from meetily_backend.stt import BatchSTT, ListenStream, SttConfig, SttError, SttResult, TimeMap

SECOND = b"\x01\x00" * 16000  # 1 s of 16-bit PCM


@pytest.fixture(scope="module")
def server():
    with FakeSttServer() as s:
        yield s


@pytest.fixture(autouse=True)
def reset(server, monkeypatch):
    st = server.state
    st.cold_health = st.cold_batch = st.warming_closes = st.reject_live_429 = 0
    st.drop_after_bytes = st.reconnect_after_bytes = None
    st.batch_calls.clear()
    st.live_queries.clear()
    st.connections = 0
    monkeypatch.setattr(stt, "RETRY_DELAYS", (0.05, 0.05, 0.05))
    monkeypatch.setattr(stt, "LIVE_WARMING_DELAY", 0.05)


def cfg(server, key=GOOD_KEY, language=None):
    return SttConfig(server.url, key, language)


async def run_stream(stream: ListenStream, chunks: list[tuple[bytes, float]], settle: float = 0.0) -> list:
    await stream.open()
    for pcm, start in chunks:
        await stream.send_audio(pcm, start)
        await stream.finalize()
    await asyncio.sleep(settle)  # a stop does not wait for a new connection
    finish = asyncio.ensure_future(stream.finish())
    items = [item async for item in stream.results()]
    await finish
    return items


def finals(items):
    return [(r.text, round(r.start_s, 2), round(r.end_s, 2)) for r in items if isinstance(r, SttResult) and r.is_final]


def test_time_map_converts_connection_time_to_recording_time():
    t = TimeMap()
    t.add(10.0, 2.0)  # connection 0-2 s = recording 10-12 s
    t.add(30.0, 3.0)  # connection 2-5 s = recording 30-33 s
    assert t.to_recording(0.5) == 10.5
    assert t.to_recording(2.0) == 30.0  # a start on the boundary: the next chunk
    assert t.to_recording(2.0, end=True) == 12.0  # an end on the boundary: the chunk before
    assert t.to_recording(4.0) == 32.0
    assert t.to_recording(9.0, end=True) == 33.0  # past the end: clamped to the last chunk
    # A result that spans 2 chunks gets the start of the first and the end of the last.
    assert (t.to_recording(1.0), t.to_recording(5.0, end=True)) == (11.0, 33.0)


def test_f32_to_pcm16_clips():
    import struct

    pcm = stt.f32_to_pcm16(struct.pack("<4f", 0.0, 0.5, 1.5, -2.0))
    assert struct.unpack("<4h", pcm) == (0, 16383, 32767, -32767)


def test_listen_url():
    assert stt.listen_url("https://gw.example/modal/", None) == (
        "wss://gw.example/modal/v1/listen?language=multi&interim_results=true&encoding=linear16&sample_rate=16000&channels=1")
    assert stt.listen_url("http://127.0.0.1:9/modal", "uk").startswith("ws://127.0.0.1:9/modal/v1/listen?language=uk")


async def test_live_finals_in_recording_time(server):
    items = await run_stream(ListenStream(cfg(server, language="en")), [(SECOND * 2, 5.0), (SECOND, 20.0)])
    assert finals(items) == [("final 1", 5.0, 7.0), ("final 2", 20.0, 21.0)]
    assert any(isinstance(r, SttResult) and not r.is_final for r in items)  # partials too
    assert server.state.live_queries[0]["language"] == "en"
    assert server.state.connections == 1


async def test_live_reconnect_resets_the_time_table(server):
    server.state.reconnect_after_bytes = 2 * 32000  # Reconnect after 2 s of audio on a connection
    items = await run_stream(ListenStream(cfg(server)), [(SECOND * 2, 0.0), (SECOND, 100.0)])
    assert server.state.connections == 2
    assert finals(items) == [("final 1", 0.0, 2.0), ("final 1", 100.0, 101.0)]
    assert not [r for r in items if isinstance(r, SttError)]  # Reconnect is not an error


async def test_live_drop_reconnects_and_reports_transient_once(server):
    server.state.drop_after_bytes = 32000  # the 1st connection closes with 1011 after 1 s
    stream = ListenStream(cfg(server))
    await stream.open()
    await stream.send_audio(SECOND, 0.0)
    await stream.finalize()
    await asyncio.sleep(0.5)
    await stream.send_audio(SECOND, 50.0)
    await stream.finalize()
    finish = asyncio.ensure_future(stream.finish())
    items = [i async for i in stream.results()]
    await finish
    errors = [e.kind for e in items if isinstance(e, SttError)]
    assert errors == ["transient"]
    assert server.state.connections == 2
    # The chunk with no final is sent again on the new connection, then the next chunk.
    assert finals(items) == [("final 1", 0.0, 1.0), ("final 2", 50.0, 51.0)]


async def test_live_warming_close_retries(server):
    server.state.warming_closes = 2  # close 1013 twice while the models load
    items = await run_stream(ListenStream(cfg(server)), [(SECOND, 3.0)], settle=0.5)
    assert [e.kind for e in items if isinstance(e, SttError)] == ["warming"]
    assert finals(items) == [("final 1", 3.0, 4.0)]
    assert server.state.connections == 3


async def test_live_wrong_key_stops_without_retry(server):
    items = await run_stream(ListenStream(cfg(server, key="wrong")), [(SECOND, 0.0)])
    assert [(e.kind, e.status) for e in items] == [("auth", 401)]


async def test_live_upgrade_429_is_warming(server):
    server.state.reject_live_429 = 1
    items = await run_stream(ListenStream(cfg(server)), [(SECOND, 0.0)], settle=0.5)
    assert [e.kind for e in items if isinstance(e, SttError)] == ["warming"]
    assert finals(items) == [("final 1", 0.0, 1.0)]


async def test_live_no_network(server):
    items = await run_stream(ListenStream(SttConfig("http://127.0.0.1:9/modal", GOOD_KEY)), [(SECOND, 0.0)])
    assert [e.kind for e in items] == ["transient"]


async def test_live_queue_keeps_at_most_60_seconds(server):
    stream = ListenStream(cfg(server, key="wrong"))  # never opened: audio stays in the outbox
    for i in range(70):
        await stream.send_audio(SECOND, float(i))
    assert stream.gap_seconds == 10.0
    # The first dropped speech is reported once, so the app offers a re-transcription.
    assert [stream._results.get_nowait().kind] == ["transient"] and stream._results.empty()


async def test_finish_does_not_wait_for_a_connection_that_is_still_opening(monkeypatch):
    async def hang(reader, writer):  # accepts TCP, never answers the upgrade (a cold start)
        await asyncio.sleep(60)

    tcp = await asyncio.start_server(hang, "127.0.0.1", 0)
    port = tcp.sockets[0].getsockname()[1]
    monkeypatch.setattr(stt, "CLOSE_TIMEOUT", 0.2)
    stream = await ListenStream(SttConfig(f"http://127.0.0.1:{port}/modal", GOOD_KEY)).open()
    await stream.send_audio(SECOND, 0.0)
    finish = asyncio.ensure_future(stream.finish())
    items = [i async for i in stream.results()]
    await asyncio.wait_for(finish, 5)
    assert [e.kind for e in items] == ["timeout"]
    tcp.close()


async def test_live_handshake_drop_is_transient_and_retried():
    async def drop(reader, writer):  # closes during the HTTP upgrade
        await reader.readline()
        writer.close()

    tcp = await asyncio.start_server(drop, "127.0.0.1", 0)
    port = tcp.sockets[0].getsockname()[1]
    stream = await ListenStream(SttConfig(f"http://127.0.0.1:{port}/modal", GOOD_KEY)).open()
    await stream.send_audio(SECOND, 0.0)
    first = await asyncio.wait_for(stream._results.get(), 5)
    assert first.kind == "transient"
    await asyncio.sleep(0.2)
    assert not stream._task.done()  # still retrying, not ended by the exception
    await stream.abort()
    tcp.close()


async def test_health_and_wake(server):
    await stt.check_health(cfg(server))
    server.state.cold_health = 2
    with pytest.raises(SttError) as e:
        await stt.check_health(cfg(server))
    assert e.value.kind == "warming"
    await stt.wake(cfg(server), wait=5, delay=0.01)  # 1 more 503, then 200
    with pytest.raises(SttError) as e:
        await stt.check_health(cfg(server, key="wrong"))
    assert e.value.kind == "auth"


async def test_batch_segments_and_warming_retry(server):
    server.state.cold_batch = 1
    wav = stt.silent_wav(25.0)
    segments = await BatchSTT(warming_delay=0.01).transcribe_bytes(wav, "a.wav", SttConfig(server.url, GOOD_KEY, "uk", True))
    assert [(s.text, s.start_s, s.end_s) for s in segments] == [("batch 0", 0.0, 10.0), ("batch 1", 10.0, 20.0), ("batch 2", 20.0, 25.0)]
    assert server.state.batch_calls == [("uk", "true", 25.0)]


async def test_batch_errors(server):
    with pytest.raises(SttError) as e:
        await BatchSTT().transcribe_bytes(stt.silent_wav(2.0), "a.wav", cfg(server, key="wrong"))
    assert e.value.kind == "auth"
    with pytest.raises(SttError) as e:
        await BatchSTT().transcribe_bytes(b"not audio", "a.wav", cfg(server))
    assert e.value.kind == "bad_request" and "does not decode" in str(e.value)
    with pytest.raises(SttError) as e:
        await BatchSTT(retry_delays=(0.01,)).transcribe_bytes(stt.silent_wav(2.0), "a.wav", SttConfig("http://127.0.0.1:9", GOOD_KEY))
    assert e.value.kind == "transient"


async def test_connection_check(server):
    r = await stt.check_connection(cfg(server))
    assert (r.ok, r.kind) == (True, "ok")
    r = await stt.check_connection(cfg(server, key="wrong"))
    assert (r.ok, r.kind) == (False, "auth")
    server.state.cold_health = 1
    r = await stt.check_connection(cfg(server))
    assert (r.ok, r.kind) == (False, "warming")
