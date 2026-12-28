import asyncio
import audioop
import math
import sys
import unittest
from array import array
from enum import IntEnum
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from agent_phone_bridge.mac_bluetooth import wait_audio_link
from agent_phone_bridge.mac_sco import RouteChanged, bound_route, wideband_pcm


class Codec(IntEnum):
    CVSD = 1
    MSBC = 2


class BaseAudio:
    def __init__(self, _address, _adapter):
        self.input = bytearray()
        self.output = bytearray()
        self.capture = asyncio.Queue(maxsize=10)
        self.drained = asyncio.Event()
        self.down_state = None
        self.closed = False
        self.failure = None

    def check(self):
        if self.failure:
            raise self.failure


def tone(rate, hz, samples):
    return array(
        "h", (round(9000 * math.sin(2 * math.pi * k * hz / rate)) for k in range(samples))
    ).tobytes()


class WidebandTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        hfp = SimpleNamespace(
            HfFeature=SimpleNamespace(CODEC_NEGOTIATION=1),
            AgFeature=SimpleNamespace(CODEC_NEGOTIATION=1),
            AudioCodec=Codec,
        )
        self.modules = {
            "bumble": SimpleNamespace(hfp=hfp),
            "server.mac.adapter": SimpleNamespace(MacSCOAudio=BaseAudio),
            "server.common.contracts": SimpleNamespace(GatewayError=ValueError),
        }
        self.adapter = SimpleNamespace(
            address="fixture",
            protocol=SimpleNamespace(
                active_codec=Codec.MSBC,
                pending_codec=None,
                supports_hf_feature=lambda _feature: True,
                supports_ag_feature=lambda _feature: True,
            ),
            link=SimpleNamespace(link_type=2),
            audio_epoch=1,
            control_revision=3,
            owned_signature="current",
            call_attempted=True,
            acl_closed=False,
        )

    def route(self):
        with patch.dict(sys.modules, self.modules):
            return bound_route(self.adapter, lambda _adapter: (1, 0, 0))

    async def test_three_20_ms_frames_preserve_wideband_in_both_directions(self):
        with patch.dict(sys.modules, self.modules):
            route = self.route()
            for _ in range(3):
                await route.write(tone(24000, 5500, 480))
            self.assertEqual(route.radio_rate, 16000)
            self.assertEqual(route.capture_rate, 24000)
            self.assertEqual(len(route.output), 1920)
            incoming = tone(16000, 500, 960)
            outgoing = b"".join(route.receive(incoming[i : i + 240]) for i in range(0, len(incoming), 240))
            self.assertEqual(route.capture.qsize(), 3)
            captured = b"".join([await route.read() for _ in range(3)])
            self.assertAlmostEqual(len(captured), 2880, delta=4)
            self.assertAlmostEqual(audioop.cross(captured, 2) / 0.12, 500, delta=20)
            self.assertEqual(len(outgoing), len(incoming))
            self.assertGreater(audioop.rms(outgoing, 2), 3500)
            self.assertAlmostEqual(audioop.cross(outgoing, 2) / 0.12, 5500, delta=25)
            self.assertFalse(route.output)

    async def test_legacy_phone_uses_existing_cvsd_path(self):
        self.adapter.protocol.supports_ag_feature = lambda _feature: False
        with patch.dict(sys.modules, self.modules):
            route = self.route()
            self.assertEqual(route.codec, Codec.CVSD)
            self.assertEqual(route.radio_rate, 8000)
            await route.write(bytes(960))
            self.assertEqual(len(route.output), 320)
            self.assertEqual(route.receive(bytes(320)), bytes(320))
            self.assertAlmostEqual(len(await route.read()), 960, delta=4)

    async def test_codec_change_or_new_link_silences_queued_speech(self):
        with patch.dict(sys.modules, self.modules):
            for attribute, replacement in (("pending_codec", Codec.CVSD), ("active_codec", Codec.CVSD)):
                route = self.route()
                await route.write(tone(24000, 6000, 480))
                setattr(self.adapter.protocol, attribute, replacement)
                self.assertEqual(route.receive(bytes(240)), bytes(240))
                self.assertFalse(route.output)
                with self.assertRaises(RouteChanged):
                    route.check()
                self.adapter.protocol.active_codec = Codec.MSBC
                self.adapter.protocol.pending_codec = None
                with self.assertRaises(RouteChanged):
                    route.check()
            route = self.route()
            await route.write(tone(24000, 6000, 480))
            self.adapter.audio_epoch += 1
            self.assertEqual(route.receive(bytes(240)), bytes(240))
            self.assertFalse(route.output)

    def test_bandlimited_conversion_retains_phase_and_rejects_mirror(self):
        samples = tone(24000, 6000, 480)
        converted, _ = wideband_pcm(samples, None)
        state = None
        fragments = []
        for i in range(0, len(samples), 14):
            chunk, state = wideband_pcm(samples[i : i + 14], state)
            fragments.append(chunk)
        self.assertEqual(b"".join(fragments), converted)
        steady = memoryview(converted).cast("h")[32:]

        def level(hz):
            phase = 2 * math.pi * hz / 16000
            return math.hypot(
                *(
                    sum(value * fn(phase * i) for i, value in enumerate(steady))
                    for fn in (math.sin, math.cos)
                )
            )

        self.assertGreater(level(6000) / len(steady), 4000)
        self.assertLess(level(2000) / level(6000), 0.001)

    async def test_new_audio_route_never_reuses_old_packets(self):
        self.adapter.rx_packets = 10
        self.adapter.bad_packets = 0
        self.adapter.audio_failure = None
        active = AsyncMock()
        with patch("agent_phone_bridge.mac_bluetooth.exact_row", active):
            pending = asyncio.create_task(wait_audio_link(self.adapter, "+12025550123"))
            await asyncio.sleep(0.03)
            self.assertFalse(pending.done())
            self.adapter.rx_packets += 4
            self.adapter.audio_epoch += 1
            with self.assertRaises(RouteChanged):
                await asyncio.wait_for(pending, 0.5)
            active.assert_not_awaited()
