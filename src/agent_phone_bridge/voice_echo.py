"""Echo cancellation against PCM actually written to the Bluetooth controller."""

import audioop
import time


class EchoReference:
    def __init__(self, rate):
        self.rate = rate
        self.block = rate // 25
        self.bytes_ms = rate // 500
        self.sent = bytearray()
        self.raw = bytearray()
        self.state = None
        self.last = None
        self.frames = 0
        self.delay = self.gain = None
        self.locked_frames = self.last_match = 0
        self.settle_until = self.total = 0

    def packet(self, pcm, outgoing):
        now = time.monotonic()
        if (
            self.last is not None
            and self.total < self.bytes_ms * 3000
            and round((now - self.last) * 1000) > 25
        ):
            self.settle_until = now + 0.14
        self.last = now
        self.raw.extend(pcm)
        self.sent.extend(outgoing)
        del self.sent[: -800 * self.bytes_ms]
        self.total += len(outgoing)

    def echo_reference(self, raw, level):
        # Match in a sparse search first, then verify the winning candidates
        # against the original 16-bit frame. No low-rate signal leaves this method.
        sent = self.sent

        def subtract(off):
            ref = bytes(sent[off : off + len(raw)])
            if len(ref) != len(raw) or audioop.rms(ref, 2) <= 80:
                return None
            gain = audioop.findfactor(raw, ref)
            if not 0.015 <= abs(gain) <= 1.35:
                return None
            residual = audioop.add(raw, audioop.mul(ref, 2, -gain), 2)
            # Account for unconsumed input. A 20 ms ASR frame and a 7.5 ms
            # radio packet rarely end together. Learn only on dominant echo.
            delay = len(sent) - len(raw) - len(self.raw) - off
            if delay < 0:
                return None
            if audioop.rms(residual, 2) <= level * 0.42:
                consistent = (
                    self.delay == delay
                    and self.frames - self.last_match <= 4
                    and abs(gain - self.gain) <= abs(self.gain) * 0.2
                )
                self.locked_frames = self.locked_frames + 1 if consistent else 1
                self.delay, self.gain, self.last_match = delay, gain, self.frames
                return residual
            # During overlap never fit caller speech. Subtract only a recent,
            # stable echo path and only if it reduces the observed energy.
            if (
                self.locked_frames >= 3
                and delay == self.delay
                and self.frames - self.last_match <= 30
                and gain * self.gain > 0
            ):
                mixed = audioop.add(raw, audioop.mul(ref, 2, -self.gain), 2)
                if audioop.rms(mixed, 2) < level:
                    return mixed
            return None

        if self.delay is not None:
            off = len(sent) - len(raw) - len(self.raw) - self.delay
            if off >= 0:
                res = subtract(off)
                if res is not None:
                    return res
        step = 8 if self.rate == 16000 else 4
        sparse = memoryview(raw).cast("h")[::step].tobytes()
        if audioop.rms(sparse, 2) < 10:
            return None
        for phase in range(step):
            search = memoryview(sent).cast("h")[phase::step].tobytes()
            if len(search) < len(sparse):
                break
            if not any(search[: len(sparse)]):
                search = b"\x01" + search[1:]
            pos, _ = audioop.findfit(search, sparse)
            off = 2 * (pos * step + phase)
            res = subtract(off)
            if res is not None:
                return res
        return None

    def clean(self):
        raw = bytes(self.raw[: self.block])
        del self.raw[: self.block]
        if len(raw) != self.block:
            raise RuntimeError("capture_desync")
        self.frames += 1
        level = audioop.rms(raw, 2)
        if level >= 45 and len(self.sent) >= len(raw) and audioop.rms(self.sent, 2) > 30:
            residual = self.echo_reference(raw, level)
            if residual is not None:
                raw = residual
        pcm, self.state = audioop.ratecv(raw, 2, 1, self.rate, 24000, self.state)
        return pcm

    def clear(self):
        self.raw.clear()
        self.sent.clear()
        self.state = None
