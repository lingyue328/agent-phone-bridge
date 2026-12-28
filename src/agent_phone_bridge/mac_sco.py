"""Bluetooth HFP codec negotiation and bounded, call-scoped PCM routing."""

import asyncio
import audioop
import math
from array import array
from contextlib import contextmanager

from .voice_echo import EchoReference

SYNTHESIS_RATE = 24000
WIDEBAND_RATE = 16000
NARROWBAND_RATE = 8000
FRAME_BYTES = SYNTHESIS_RATE // 25  # 20 ms of mono PCM16.
DELAY = 8


class RouteChanged(RuntimeError):
    pass


def midpoint_filter():
    # Interpolate the fractional sample with a Blackman-windowed sinc.
    # The alternate output samples are integral positions in the input.
    taps = []
    for k in range(2 * DELAY + 2):
        offset = k - DELAY - 0.5
        phase = math.pi * offset / (DELAY + 0.5)
        window = 0.42 + 0.5 * math.cos(phase) + 0.08 * math.cos(2 * phase)
        taps.append(window * math.sin(math.pi * offset) / (math.pi * offset))
    scale = sum(taps)
    return tuple(value / scale for value in taps)


MIDPOINT = midpoint_filter()


def wideband_pcm(pcm, state):
    """Convert 24 kHz to 16 kHz with continuous phase across PCM chunks."""
    history_size = 2 * (len(MIDPOINT) - 1)
    history, phase = state or (bytes(history_size), 0)
    data = history + pcm
    samples = memoryview(data).cast("h")
    result = array("h")
    for i in range(len(MIDPOINT) - 1, len(samples)):
        if phase == 0:
            result.append(samples[i - DELAY])
        elif phase == 2:
            sample = round(
                sum(tap * value for tap, value in zip(MIDPOINT, samples[i - len(MIDPOINT) + 1 : i + 1]))
            )
            result.append(min(32767, max(-32768, sample)))
        phase = (phase + 1) % 3
    return result.tobytes(), (data[-history_size:], phase)


def supports_wideband(protocol):
    from bumble import hfp

    return protocol.supports_hf_feature(hfp.HfFeature.CODEC_NEGOTIATION) and protocol.supports_ag_feature(
        hfp.AgFeature.CODEC_NEGOTIATION
    )


def hfp_codec(protocol):
    from bumble import hfp

    return protocol.active_codec if supports_wideband(protocol) else hfp.AudioCodec.CVSD


@contextmanager
def negotiate(pair_module):
    """Advertise both codecs on this HFP session, without changing Bumble globally."""
    from bumble import hfp

    class WidebandProtocol(hfp.HfProtocol):
        def __init__(self, dlc, _upstream_config):
            super().__init__(
                dlc,
                hfp.HfConfiguration(
                    [hfp.HfFeature.CODEC_NEGOTIATION], [], [hfp.AudioCodec.CVSD, hfp.AudioCodec.MSBC]
                ),
            )
            self.pending_codec = None

        async def setup_codec_connection(self, codec_id):
            # Android may ask the controller for eSCO as soon as AT+BCS is sent,
            # before its OK has reached Bumble.
            if codec_id in self.supported_audio_codecs:
                self.pending_codec = hfp.AudioCodec(codec_id)
            try:
                await super().setup_codec_connection(codec_id)
            finally:
                self.pending_codec = None

    original = pair_module.hfp

    class SessionProfile:
        HfProtocol = WidebandProtocol

        def __getattr__(self, field):
            return getattr(original, field)

    pair_module.hfp = SessionProfile()
    try:
        yield
    finally:
        pair_module.hfp = original


def acceptor_type():
    from bumble import hci, hfp
    from server.common.contracts import GatewayError
    from server.mac.adapter import MacPhoneAdapter

    class NegotiatedPhone(MacPhoneAdapter):
        def requested(self, link_type):
            if not self.call_attempted or self.acl_closed or self.link or self.accept_tasks:
                return
            codec = self.protocol.pending_codec or hfp_codec(self.protocol)
            if link_type == 0:
                if codec == hfp.AudioCodec.CVSD:
                    super().requested(link_type)
                return
            params = (
                hfp.DefaultCodecParameters.ESCO_MSBC_T2
                if codec == hfp.AudioCodec.MSBC
                else hfp.DefaultCodecParameters.ESCO_CVSD_S3
            )
            epoch = self.audio_epoch
            self.audio_failure = None

            async def accept():
                if not self.call_attempted or self.acl_closed or self.link or self.audio_epoch != epoch:
                    return
                try:
                    await self.transport.guarded(
                        self.device.send_async_command(
                            hci.HCI_Enhanced_Accept_Synchronous_Connection_Request_Command(
                                bd_addr=self.connection.peer_address, **hfp.ESCO_PARAMETERS[params].asdict()
                            )
                        ),
                        5,
                    )
                except Exception:  # noqa: BLE001  HCI failures are sanitized for the operator.
                    if not self.link and self.audio_epoch == epoch:
                        self.audio_failure = GatewayError("sco_accept_failed", 503)
                        self.sco_ready.set()

            task = asyncio.create_task(accept())
            self.accept_tasks.add(task)
            task.add_done_callback(self.accept_tasks.discard)

    return NegotiatedPhone


async def request_audio(adapter):
    from bumble import hci, hfp

    if supports_wideband(adapter.protocol):
        await adapter.transport.guarded(adapter.protocol.setup_audio_connection(), 2)
    elif hfp_codec(adapter.protocol) == hfp.AudioCodec.CVSD:
        params = hfp.ESCO_PARAMETERS[hfp.DefaultCodecParameters.ESCO_CVSD_S3]
        await adapter.transport.guarded(
            adapter.device.send_async_command(
                hci.HCI_Enhanced_Setup_Synchronous_Connection_Command(
                    connection_handle=adapter.connection.handle, **params.asdict()
                )
            ),
            2,
        )


def bound_route(adapter, indicators):
    from bumble import hfp
    from server.common.contracts import GatewayError
    from server.mac.adapter import MacSCOAudio

    class BoundSCO(MacSCOAudio):
        def __init__(self):
            super().__init__(adapter.address, adapter)
            self.link = adapter.link
            self.epoch = adapter.audio_epoch
            self.signature = adapter.owned_signature
            self.revision = adapter.control_revision
            self.codec = hfp_codec(adapter.protocol)
            self.wideband = self.codec == hfp.AudioCodec.MSBC
            if self.codec not in (hfp.AudioCodec.CVSD, hfp.AudioCodec.MSBC) or (
                self.wideband and self.link.link_type == 0
            ):
                raise RouteChanged
            self.radio_rate = WIDEBAND_RATE if self.wideband else NARROWBAND_RATE
            self.capture_rate = SYNTHESIS_RATE
            self.echo = EchoReference(self.radio_rate)
            self.MAX_PLAYBACK_BYTES = self.radio_rate * 2 // 5

        def matches(self):
            return (
                adapter.link is self.link
                and adapter.audio_epoch == self.epoch
                and adapter.call_attempted
                and adapter.owned_signature == self.signature
                and not adapter.acl_closed
                and adapter.protocol.pending_codec in (None, self.codec)
                and hfp_codec(adapter.protocol) == self.codec
                and (adapter.control_revision == self.revision or indicators(adapter) == (1, 0, 0))
            )

        def check(self):
            super().check()
            if not self.matches():
                raise RouteChanged

        def flush(self):
            self.output.clear()
            self.down_state = None
            self.drained.set()

        def receive(self, pcm):
            if not self.matches():
                self.failure = self.failure or RouteChanged()
            if self.closed or self.failure:
                self.flush()
                self.echo.clear()
                return bytes(len(pcm))

            # The controller supplies linear PCM at the negotiated rate.
            frame_bytes = self.radio_rate // 25
            complete = ((len(self.echo.raw) % frame_bytes) + len(pcm)) // frame_bytes
            if complete > self.capture.maxsize - self.capture.qsize():
                self.failure = GatewayError("audio_backpressure", 409)
                self.flush()
                self.echo.clear()
                return bytes(len(pcm))
            outgoing = bytes(self.output[: len(pcm)]).ljust(len(pcm), b"\x00")
            del self.output[: len(pcm)]
            self.echo.packet(pcm, outgoing)
            for _ in range(complete):
                self.capture.put_nowait(None)
            self.drained.set()
            return outgoing

        async def read(self):
            # Monitor ownership even if a disconnected controller stops sending.
            while True:
                self.check()
                try:
                    await asyncio.wait_for(self.capture.get(), 0.1)
                except TimeoutError:
                    continue
                self.check()
                return self.echo.clean()

        async def write(self, pcm):
            self.check()
            if not pcm or len(pcm) % 2 or len(pcm) > FRAME_BYTES:
                raise GatewayError("invalid_pcm_frame", 400)
            if self.wideband:
                converted, state = wideband_pcm(pcm, self.down_state)
            else:
                converted, state = audioop.ratecv(
                    pcm, 2, 1, SYNTHESIS_RATE, self.radio_rate, self.down_state
                )
            while len(self.output) + len(converted) > self.MAX_PLAYBACK_BYTES:
                self.drained.clear()
                self.check()
                try:
                    await asyncio.wait_for(self.drained.wait(), 0.2)
                except TimeoutError:
                    raise GatewayError("audio_backpressure", 409) from None
            self.check()
            self.down_state = state
            self.output.extend(converted)

        async def close(self):
            self.echo.clear()
            await super().close()

    return BoundSCO()
