"""One reviewed Android SIM call over the pinned HFP transport."""

import asyncio
import audioop
import re
import sys
import time
from contextlib import aclosing, suppress

from .bailian import Bailian, CloudError
from .control import CallOutcome
from .mac_runtime import configure, exclusive_controller, selected_address
from .mac_sco import FRAME_BYTES as FRAME
from .mac_sco import (
    WIDEBAND_RATE,
    RouteChanged,
    acceptor_type,
    bound_route,
    negotiate,
    request_audio,
    supports_wideband,
)
from .queue import RequestError
from .voice_audio import pace_opening, telephone_filter
from .voice_endpoint import (
    INTRO_FRAMES,
    MIN_VOICE_FRAMES,
    PICKUP_SECONDS,
    Endpoint,
    is_stop,
    parts,
)


class CallGone(RuntimeError):
    pass


class UnsafeCall(RuntimeError):
    pass


class AudioUnavailable(RuntimeError):
    pass


def number(raw):
    digits = re.sub(r"[+ ()-]", "", (raw or "").strip('"'))
    if re.fullmatch(r"861\d{10}", digits):
        return digits[2:]
    return digits


def owned(adapter, row, destination):
    return (
        number(row.number) == number(destination)
        and int(row.direction) == 0
        and int(row.mode) == 0
        and not int(row.multi_party)
        and adapter.owned_signature == adapter.signature(row)
        and adapter.owned_call_id is not None
        and adapter.call_attempted
    )


def indicators(adapter):
    current = {entry.indicator.name: int(entry.current_status) for entry in adapter.protocol.ag_indicators}
    return tuple(current.get(key) for key in ("CALL", "CALL_SETUP", "CALL_HELD"))


async def exact_row(adapter, destination):
    rows = await adapter.call_info()
    if not rows and indicators(adapter) == (0, 0, 0):
        raise CallGone
    if len(rows) != 1 or not owned(adapter, rows[0], destination):
        raise UnsafeCall
    return rows[0]


async def wait_answer(adapter, destination):
    try:
        async with asyncio.timeout(45):
            consecutive = 0
            while True:
                row = await exact_row(adapter, destination)
                if int(row.status) == 0:
                    return
                if int(row.status) not in (2, 3):
                    raise UnsafeCall
                # Some Android phones leave CLCC on alerting after answer.
                if adapter.link and indicators(adapter) == (1, 0, 0):
                    from bumble import hfp

                    live = await adapter.protocol.execute_command(
                        "AT+CIND?", response_type=hfp.AtResponseType.SINGLE
                    )
                    current = dict(
                        zip(
                            (i.indicator.name for i in adapter.protocol.ag_indicators),
                            (int(value) for value in live.parameters),
                        )
                    )
                    if tuple(current.get(k) for k in ("CALL", "CALL_SETUP", "CALL_HELD")) == (1, 0, 0):
                        consecutive += 1
                        if consecutive == 2:
                            return
                    else:
                        consecutive = 0
                else:
                    consecutive = 0
                await asyncio.sleep(0.3)
    except TimeoutError:
        raise CallGone from None


class Audio:
    """A single SCO link, with silence at underrun and bounded in-memory buffers."""

    def __init__(self, route):
        self.route = route
        self.adapter = route.adapter
        self.frames = asyncio.Queue(maxsize=40)

    async def collect(self):
        while True:
            frame = await self.route.read()
            if self.frames.full():
                self.frames.get_nowait()
            self.frames.put_nowait(frame)

    async def monitor(self, destination):
        while True:
            row = await exact_row(self.adapter, destination)
            if int(row.status) not in (0, 2, 3) or indicators(self.adapter)[2]:
                raise UnsafeCall
            self.route.check()
            await asyncio.sleep(0.35)

    async def play(self, stream):
        chunks = asyncio.Queue(maxsize=8)
        pcm = bytearray()

        async def fill():
            try:
                async with aclosing(stream):
                    async for chunk in stream:
                        await chunks.put(chunk)
            except Exception as error:  # noqa: BLE001  Deliver provider errors to the calling task.
                await chunks.put(error)
            else:
                await chunks.put(None)

        producer = asyncio.create_task(fill())
        try:
            while (chunk := await chunks.get()) is not None:
                if isinstance(chunk, Exception):
                    raise chunk
                pcm.extend(chunk)
                while len(pcm) >= FRAME:
                    await self.route.write(bytes(pcm[:FRAME]))
                    del pcm[:FRAME]
            if pcm:
                if len(pcm) % 2:
                    raise CloudError("Speech synthesis returned invalid PCM.")
                await self.route.write(bytes(pcm))
            async with asyncio.timeout(1):
                while self.route.output:
                    self.route.check()
                    await asyncio.sleep(0.012)
        finally:
            producer.cancel()
            await asyncio.gather(producer, return_exceptions=True)

    async def greet(self, opening, answered):
        listening_at = time.monotonic()
        ready_at = max(listening_at + INTRO_FRAMES * 0.02, answered + PICKUP_SECONDS)
        frames = 0
        detection = Endpoint()
        while True:
            frame = await asyncio.wait_for(self.frames.get(), 0.8)
            now = time.monotonic()
            detection.feed(frame, False, now)
            frames += 1
            stable = now >= self.route.echo.settle_until or now >= ready_at + 0.20
            onset_clear = not detection.hits or now >= ready_at + 0.28
            if frames >= INTRO_FRAMES and now >= ready_at and stable and onset_clear and not detection.data:
                break

        if self.route.radio_rate == 8000:
            opening = telephone_filter(8000)(opening)
        lead = INTRO_FRAMES * FRAME
        if len(opening) > lead and not any(opening[:lead]):
            opening = opening[lead:]
        await self.play(one_chunk(opening))

    async def listen(self, cloud, idle_seconds):
        loop = asyncio.get_running_loop()
        deadline = loop.time() + idle_seconds
        while loop.time() < deadline:
            detection = Endpoint()
            try:
                async with asyncio.timeout_at(deadline):
                    while not detection.data or detection.hits < MIN_VOICE_FRAMES:
                        detection.feed(await self.frames.get(), False, loop.time())
            except TimeoutError:
                return None

            async def utterance(detection):
                state = None
                rate = self.route.capture_rate
                frames = list(detection.data)
                while True:
                    if len(frames) >= 5:
                        pcm = b"".join(frames)
                        frames.clear()
                        pcm, state = audioop.ratecv(pcm, 2, 1, rate, WIDEBAND_RATE, state)
                        yield pcm
                    frame = await asyncio.wait_for(self.frames.get(), 0.8)
                    frames.append(frame)
                    event, _ = detection.feed(frame, False, loop.time())
                    if event in ("end", "segment"):
                        break
                if frames:
                    yield audioop.ratecv(b"".join(frames), 2, 1, rate, WIDEBAND_RATE, state)[0]

            transcript = await cloud.transcribe(utterance(detection))
            if transcript:
                return transcript
        return None


async def one_chunk(pcm):
    yield pcm


async def dialogue(audio, cloud, purpose, first, opening, answered, idle_seconds):
    history = [{"role": "assistant", "content": first}]
    await audio.greet(opening, answered)
    heard = 0
    while True:
        transcript = await audio.listen(cloud, idle_seconds)
        if transcript is None:
            return "silence"
        if not transcript:
            continue
        heard += 1
        if is_stop(transcript) or transcript.casefold().strip("。！!?.， ") in {"hang up", "goodbye"}:
            return "recipient_ended"
        history.append({"role": "user", "content": transcript})
        answer, done = await cloud.turn(purpose, history)
        if done and heard == 1:
            # One answer can be a simple yes/no or an identity check. Give it a follow-up.
            answer, _ = await cloud.turn(
                purpose + " 对方只回答过一次。继续一个与原任务相关的核对或问题，保留对话。",
                history,
            )
            done = False
        for phrase in parts(answer):
            await audio.play(cloud.speech(phrase, radio_rate=audio.route.radio_rate))
        if done:
            return "conversation_ended"
        history.append({"role": "assistant", "content": answer})


async def wait_audio_link(adapter, destination):
    started = asyncio.get_running_loop().time()
    expected = adapter.owned_signature
    requested = False
    observed = None
    try:
        async with asyncio.timeout(6):
            while True:
                if adapter.owned_signature != expected or not expected or adapter.acl_closed:
                    raise RouteChanged
                if adapter.link:
                    if adapter.audio_failure:
                        raise adapter.audio_failure
                    identity = (adapter.link, adapter.audio_epoch)
                    if observed is None:
                        observed = identity
                        incoming = adapter.rx_packets - adapter.bad_packets
                    elif identity != observed:
                        raise RouteChanged
                    elif adapter.rx_packets - adapter.bad_packets - incoming >= 4:
                        break
                elif observed is not None:
                    raise RouteChanged
                elif (
                    not requested
                    and not adapter.accept_tasks
                    and asyncio.get_running_loop().time() - started > 1.25
                ):
                    await exact_row(adapter, destination)
                    if adapter.owned_signature != expected:
                        raise RouteChanged
                    if not adapter.accept_tasks and not adapter.link:
                        requested = True
                        adapter.audio_failure = None
                        await request_audio(adapter)
                await asyncio.sleep(0.025)
        await exact_row(adapter, destination)
        if (adapter.link, adapter.audio_epoch) != observed:
            raise RouteChanged
    except TimeoutError as exc:
        raise AudioUnavailable from exc


async def run_audio(adapter, destination, play):
    await wait_audio_link(adapter, destination)
    route = bound_route(adapter, indicators)
    await asyncio.wait_for(route.start(), 2)
    print(f"Bluetooth audio: {route.codec.name}, {route.radio_rate // 1000} kHz", file=sys.stderr)
    audio = Audio(route)
    conversation = asyncio.create_task(play(audio))
    tasks = [
        conversation,
        asyncio.create_task(audio.collect()),
        asyncio.create_task(audio.monitor(destination)),
    ]
    try:
        ready, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in tasks[1:]:
            if task in ready:
                task.result()
        return conversation.result()
    finally:
        await route.close()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def finish_owned(adapter, destination):
    if adapter.acl_closed or adapter.transport.failure:
        raise UnsafeCall
    try:
        row = await exact_row(adapter, destination)
    except CallGone:
        return
    if int(row.status) not in (0, 2, 3):
        raise UnsafeCall
    if not await adapter.hangup_owned(adapter.address, adapter.owned_call_id, adapter.owned_signature):
        if await adapter.call_info() or indicators(adapter) != (0, 0, 0):
            raise UnsafeCall
        return
    async with asyncio.timeout(5):
        while await adapter.call_info() or indicators(adapter) != (0, 0, 0):
            await asyncio.sleep(0.2)


async def phone_session(selected, operation, *, pair=False):
    from server.mac.native import acipc_pair

    class ExistingPairOnly(acipc_pair.NumericDelegate):
        async def compare_numbers(self, number, digits):
            return False

    result = None
    phone_type = acceptor_type()

    async def connected(device, connection, protocol, transport):
        nonlocal result
        if not connection.is_encrypted:
            raise UnsafeCall
        adapter = phone_type(selected, device, connection, protocol, transport)
        try:
            if indicators(adapter) != (0, 0, 0) or await adapter.call_info() or adapter.link:
                raise RequestError("The phone is busy, or the SIM call state could not be verified.")
            result = (
                await operation(adapter)
                if operation
                else {
                    "android_hfp": "authenticated_idle",
                    "wideband_negotiation": supports_wideband(protocol),
                }
            )
        finally:
            # Do not let the generic adapter hang up any other call after an uncertain result.
            adapter.call_attempted = False
            await adapter.close()

    # acipc_pair emits structured status messages. Pairing is the only mode that
    # needs its terminal prompt; diagnostics and calls return our redacted receipt.
    if not pair:
        original_emit = acipc_pair.emit
        acipc_pair.emit = lambda *args, **kwargs: None
    try:
        with negotiate(acipc_pair):
            await acipc_pair.run(
                selected, on_ready=connected, delegate=None if pair else ExistingPairOnly()
            )
    finally:
        if not pair:
            acipc_pair.emit = original_emit
    if result is None:
        raise UnsafeCall
    return result


async def check_hardware(*, pair=False):
    selected = selected_address()
    configure()
    with exclusive_controller():
        async with asyncio.timeout(85):
            return await phone_session(selected, None, pair=pair)


class MacBluetoothDialer:
    def __init__(self, cloud, selected, max_seconds, idle_seconds):
        self.cloud = cloud
        self.selected = selected
        self.max_seconds = max_seconds
        self.idle_seconds = idle_seconds

    @classmethod
    def from_environment(cls):
        import os

        try:
            maximum = int(os.environ.get("PHONE_BRIDGE_MAX_SECONDS", "60"))
            idle = int(os.environ.get("PHONE_BRIDGE_IDLE_SECONDS", "10"))
            if not 15 <= maximum <= 300 or not 4 <= idle <= 30:
                raise ValueError
        except ValueError as exc:
            raise RequestError("Use 15–300 max call seconds and 4–30 seconds of silence.") from exc
        cloud = Bailian.from_environment()
        selected = selected_address()
        configure()
        return cls(cloud, selected, maximum, idle)

    async def call(self, destination, purpose):
        try:
            first, _ = await self.cloud.turn(purpose, [])
            opening = bytearray()
            async with aclosing(self.cloud.speech(first, first=True)) as chunks:
                async for chunk in chunks:
                    opening.extend(chunk)
            if not opening or len(opening) % 2 or len(opening) > 480_000:
                return CallOutcome("opening_audio_invalid")
            opening = pace_opening(bytes(opening), first, delegated=True)
        except Exception:  # noqa: BLE001  Keep SDK errors and private parameters out of receipts.
            return CallOutcome("cloud_unavailable_before_dial")

        async def converse(adapter):
            started = time.monotonic()
            answered = None
            result = "no_answer"
            try:
                await adapter.operate(adapter.address, "dial", value=destination)
                await wait_answer(adapter, destination)
                answered = time.monotonic()

                async def play(audio):
                    return await dialogue(
                        audio, self.cloud, purpose, first, opening, answered, self.idle_seconds
                    )

                async with asyncio.timeout(self.max_seconds):
                    result = await run_audio(adapter, destination, play)
            except CallGone:
                result = "remote_ended" if answered else "no_answer"
            except AudioUnavailable:
                result = "audio_not_ready"
            except TimeoutError:
                result = "call_time_limit" if answered else "setup_timeout"
            except (UnsafeCall, RouteChanged):
                raise
            except Exception:  # noqa: BLE001  Keep SDK errors and private parameters out of receipts.
                # A normal remote release can tear down SCO just before the next CLCC poll.
                with suppress(CallGone):
                    await exact_row(adapter, destination)
                    result = "audio_or_cloud_error" if answered else "dial_error"
                if result == "no_answer" and answered:
                    result = "remote_ended"
            finally:
                if adapter.call_attempted:
                    await finish_owned(adapter, destination)
            return CallOutcome(result, round((answered - started) * 1000) if answered else None)

        with exclusive_controller():
            async with asyncio.timeout(100 + self.max_seconds):
                return await phone_session(self.selected, converse)
