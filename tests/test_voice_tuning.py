import audioop
import math
import random
import unittest
from array import array
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from agent_phone_bridge.mac_bluetooth import FRAME, Audio
from agent_phone_bridge.voice_audio import level_voice, pace_opening, soften_hiss, telephone_filter
from agent_phone_bridge.voice_echo import EchoReference
from agent_phone_bridge.voice_endpoint import INTRO_FRAMES, PICKUP_SECONDS, Endpoint, is_stop


def tone(hz, seconds, level=7000):
    return array(
        "h", (round(level * math.sin(2 * math.pi * hz * i / 24000)) for i in range(round(24000 * seconds)))
    ).tobytes()


class TuningTests(unittest.IsolatedAsyncioTestCase):
    def test_first_sentence_separately_slows_voiced_phrases(self):
        first = tone(360, 0.58)
        second = tone(540, 0.56)
        pause = bytes(round(48000 * 0.16))
        original = bytes(2400) + first + pause + second + bytes(4320)
        opening = pace_opening(original, "您好，我想请问一下。", delegated=True)
        self.assertGreater(len(opening), len(original) + 11520)
        self.assertEqual(opening[:11520], bytes(11520))
        self.assertIn(pause, opening)
        self.assertTrue(opening.endswith(bytes(4200)))

    def test_telephone_band_contains_high_band_only_when_negotiated(self):
        samples = tone(5500, 0.14)
        filtered_wide = telephone_filter(16000)(samples)
        filtered_narrow = telephone_filter(8000)(samples)
        self.assertGreater(audioop.rms(filtered_wide[2400:], 2), 4300)
        self.assertLess(audioop.rms(filtered_narrow[2400:], 2), 20)
        stream = telephone_filter(16000)
        self.assertEqual(
            b"".join(stream(samples[i : i + 398]) for i in range(0, len(samples), 398)), filtered_wide
        )

    async def test_hiss_decreases_without_losing_the_next_voiced_frame(self):
        rng = random.Random(4)
        hiss = array("h", (rng.randint(-800, 800) for _ in range(9600))).tobytes()
        voiced = tone(360, 0.1)

        async def fixture():
            yield hiss
            yield voiced

        processed = [frame async for frame in soften_hiss(level_voice(fixture()))]
        self.assertLess(audioop.rms(processed[0][-1920:], 2), audioop.rms(hiss[-1920:], 2) * 0.35)
        self.assertGreater(audioop.rms(processed[1], 2), 3500)

    def test_only_actual_playback_samples_form_the_echo_reference(self):
        rng = random.Random(8)
        sample = lambda: array("h", (rng.randint(-4500, 4500) for _ in range(320))).tobytes()
        reference = EchoReference(16000)
        previous = bytes(640)
        for _ in range(12):
            outgoing = sample()
            incoming = audioop.mul(previous, 2, 0.27)
            reference.packet(incoming, outgoing)
            residual = reference.clean()
            previous = outgoing
        self.assertLess(audioop.rms(residual, 2), 50)
        incoming = tone(500, 0.02)[:640]
        reference.packet(incoming, bytes(640))
        self.assertGreater(audioop.rms(reference.clean(), 2), 3900)

    def test_endpoint_preserves_pause_and_accepts_complete_stop_instructions(self):
        detector = Endpoint()
        voiced = tone(520, 0.02)
        for i in range(10):
            detector.feed(voiced, False, i * 0.02)
        for i in range(18):
            event, _ = detector.feed(bytes(FRAME), False, (10 + i) * 0.02)
            self.assertNotEqual(event, "end")
        event, pcm = detector.feed(bytes(FRAME), False, 0.56)
        self.assertEqual(event, "end")
        self.assertIn(voiced, pcm)
        self.assertTrue(is_stop("请挂断吧"))
        self.assertFalse(is_stop("先别挂断"))
        self.assertFalse(is_stop("不要结束通话"))

    async def test_opening_honors_pickup_clock_and_does_not_add_second_padding(self):
        route = SimpleNamespace(adapter=None, radio_rate=16000, echo=SimpleNamespace(settle_until=0))
        audio = Audio(route)
        audio.play = AsyncMock()
        now = 0.0

        def clock():
            return now

        async def read():
            nonlocal now
            now += 0.02
            return bytes(FRAME)

        opening = bytes(24 * 240 * 2) + tone(400, 0.5)
        # Test a cold audio link and an audio link that had already taken 0.7 s to establish.
        for answered in (0.0, -0.7):
            now = 0.0
            with (
                patch("agent_phone_bridge.mac_bluetooth.time", SimpleNamespace(monotonic=clock)),
                patch.object(audio.frames, "get", side_effect=read),
            ):
                await audio.greet(opening, answered)
            self.assertGreaterEqual(now + 0.0001, max(INTRO_FRAMES * 0.02, answered + PICKUP_SECONDS))
            self.assertLessEqual(now, max(INTRO_FRAMES * 0.02, answered + PICKUP_SECONDS) + 0.021)
            (stream,) = audio.play.await_args.args
            self.assertEqual(b"".join([chunk async for chunk in stream]), opening[INTRO_FRAMES * FRAME :])
