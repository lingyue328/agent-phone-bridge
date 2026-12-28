"""Telephone sound processing shared with the tuned Mac call path."""

import math
import re

import numpy as np


def telephone_filter(rate):
    """24 kHz input. Filter once before the radio resampler, with stream state."""

    if rate not in (8000, 16000):
        raise ValueError("invalid_rate")

    def lowpass(hz):
        h = np.sinc(np.arange(-60, 61) * 2 * hz / 24000) * np.hamming(121)
        return h / h.sum()

    taps = lowpass(7100 if rate == 16000 else 3550)
    tail = np.zeros(120)

    def apply(raw):
        nonlocal tail
        samples = np.concatenate((tail, np.frombuffer(raw, dtype="<i2")))
        tail = samples[-120:].copy()
        out = np.convolve(samples, taps, mode="valid")
        return np.clip(out, -32767, 32767).astype("<i2").tobytes()

    return apply


def stretch(stream, factor):
    """Pitch-preserving time expansion. Carry the overlap across network chunks."""

    if not 1.0 <= factor <= 1.26:
        raise ValueError("invalid_tempo")
    hop = 480
    fade = (0.5 - 0.5 * np.cos(np.linspace(0, np.pi, hop))).astype(np.float32)
    weights = np.ones(hop, dtype=np.float32)
    x = np.empty(0, dtype=np.float32)
    offset = prev = steps = 0
    for raw in stream:
        x = np.concatenate((x, np.frombuffer(raw, dtype="<i2")))
        ready = []
        if not steps and len(x) >= 2 * hop:
            ready.append(x[:hop])
            steps = 1
        while steps:
            center = round(steps * hop / factor) - offset
            left, right = max(prev + 90, center - 144), center + 144
            if right + 2 * hop > len(x):
                break
            last = x[prev + hop : prev + 2 * hop]
            buf = x[left : right + hop]
            corr = np.correlate(buf, last, mode="valid")
            scores = corr / np.sqrt(1 + np.convolve(buf * buf, weights, "valid"))
            prev = left + int(np.argmax(scores))
            ready.append(last * (1 - fade) + x[prev : prev + hop] * fade)
            steps += 1
        if ready:
            yield np.concatenate(ready).astype("<i2").tobytes()
            offset += prev
            x = x[prev:].copy()
            prev = 0
    tail = x[hop:] if steps else x
    if len(tail):
        yield tail.astype("<i2").tobytes()


def pace_greeting(x, text, *, delegated=False):
    """Time each phrase separately when its punctuation aligns with a real pause."""

    def expand(block, syllables):
        raw = block.astype("<i2").tobytes()
        voiced = np.flatnonzero(abs(block) > 420)
        if voiced.size == 0:
            return raw
        start, end = int(voiced[0]), int(voiced[-1]) + 1
        duration = end - start
        if duration <= 2400:
            return raw
        target, ceiling = (0.285, 1.26) if delegated else (0.255, 1.20)
        factor = min(ceiling, syllables * target * 24000 / duration)
        if factor <= 1.03:
            return raw
        # Pickup padding and quiet word edges should not hide a rushed phrase.
        # Keep both edges byte-for-byte so the consonants still sound natural.
        speech = b"".join(stretch([raw[2 * start : 2 * end]], factor))
        return raw[: 2 * start] + speech + raw[2 * end :]

    counts = [
        len(re.findall(r"[\u3400-\u9fff]|[A-Za-z]+|\d", part))
        for part in re.split(r"[，。！？、；,.!?;]+", text)
    ]
    counts = [n for n in counts if n]
    frames = x[: len(x) // 240 * 240].reshape(-1, 240)
    quiet = (frames * frames).mean(axis=1) < 190**2
    edges = np.flatnonzero(np.diff(np.r_[False, quiet, False]))
    pauses = [
        (int(a) * 240, int(b) * 240)
        for a, b in edges.reshape(-1, 2)
        if b - a >= 12 and a >= 10 and b <= len(frames) - 10
    ]
    # No reliable alignment: use voiced duration, excluding long silences.
    active = len(x) - sum(b - a for a, b in pauses)
    aligned = len(counts) == len(pauses) + 1
    pieces = []
    start = 0
    for i, (a, b) in enumerate(pauses + [(len(x), len(x))]):
        n = counts[i] if aligned else sum(counts) * (a - start) / max(1, active)
        pieces.append(expand(x[start:a], n))
        pieces.append(x[a:b].astype("<i2").tobytes())
        start = b
    return b"".join(pieces)


def pace_opening(raw, text, *, greeting=True, repeat=False, delegated=False):
    """Keep the pitch. Only the opening needs radio unmute time."""

    x = np.frombuffer(raw, dtype="<i2").astype(np.float32)
    voiced = np.flatnonzero(abs(x) > 420)
    if len(voiced) < 240:
        return raw
    x = x[max(0, voiced[0] - 1200) : min(len(x), voiced[-1] + 2161)]
    if greeting:
        return bytes(240 * 2 * 24) + pace_greeting(x, text, delegated=delegated)
    syllables = len(re.findall(r"[\u3400-\u9fff]|[A-Za-z]+|\d", text))
    # Some short syntheses still rush. Lengthen by matching overlapping
    # waveform periods, never by changing the sample rate or pitch.
    factor = min(1.20, syllables * 0.22 * 24000 / len(x))
    if repeat:
        factor = max(1.12, factor)
    if factor <= 1.03:
        return raw
    if factor > 1.03 and len(x) > 2400:
        raw_speech = x.astype("<i2").tobytes()
        x = np.frombuffer(b"".join(stretch([raw_speech], factor)), dtype="<i2")
    # Preserve leading consonants and quiet word endings exactly.
    left = max(0, voiced[0] - 1200)
    right = voiced[-1] + 2161
    return raw[: 2 * left] + x.astype("<i2").tobytes() + raw[2 * right :]


async def soften_hiss(chunks):
    """Attenuate sustained, unvoiced hiss in synthesized PCM only, without buffering speech."""

    span, gain = 0, 1.0
    async for raw in chunks:
        x = np.frombuffer(raw, dtype="<i2").astype(np.float32)
        for offset in range(0, len(x), 480):
            a = x[offset : offset + 480]
            power = float(a @ a)
            if len(a) > 1:
                diff = np.diff(a)
                noisy = power > len(a) * 75**2 and float(diff @ diff) > 0.29 * power
                if noisy:
                    span += len(a)
                elif power < len(a) * 55**2:
                    span = 0
                else:
                    span = max(0, span - 4 * len(a))
                # Let ordinary s/sh initials through. Fade a long rush over
                # 80 ms, and release immediately on a voiced frame.
                target = max(0.16, 1 - max(0, span - 4320) / 2280) if noisy else 1.0
                if target != gain:
                    length = len(a) if noisy else min(96, len(a))
                    a[:length] *= np.linspace(gain, target, length, dtype=np.float32)
                    a[length:] *= target
                    gain = target
                elif gain != 1.0:
                    a *= gain
        yield x.astype("<i2").tobytes()


async def level_voice(chunks):
    """Gently even out outgoing speech. No lookahead across network boundaries."""

    gain = 1.0
    power = None
    async for raw in chunks:
        x = np.frombuffer(raw, dtype="<i2").astype(np.float32)
        if power is None:
            trim = x[: min(9600, len(x)) // 240 * 240].reshape(-1, 240)
            powers = (trim * trim).mean(1)
            audible = powers[powers > 450**2]
            if len(audible) >= 5 and max(audible) > 1000**2:
                power = float(audible.mean())
                gain = min(1.62, max(0.62, (3500**2 / power) ** 0.38))
        for offset in range(0, len(x), 480):
            frame = x[offset : offset + 480]
            rms2 = float(frame @ frame) / len(frame)
            if rms2 < 450**2:
                frame *= gain
                continue
            if power is None and rms2 > 1800**2:
                power = rms2
            if power is None:
                continue
            alpha = 1 - math.exp(-len(frame) / 7200)
            power += alpha * (rms2 - power)
            # Gradually approach a new speaking level. Do not track syllables.
            target = min(1.62, max(0.62, (3500**2 / power) ** 0.40))
            step = len(frame) / 24000
            updated = min(gain + step, max(gain - step, target))
            frame *= np.linspace(gain, updated, num=len(frame), endpoint=False, dtype=np.float32)
            gain = updated
        high = abs(x) > 26000
        x[high] = np.sign(x[high]) * (26000 + 4400 * np.tanh((abs(x[high]) - 26000) / 4400))
        yield x.astype("<i2").tobytes()


async def trim_reply(chunks):
    """Trim at most 60 ms of near-digital silence in the first buffer only."""
    first = True
    async for raw in chunks:
        if first and len(raw) >= 9600:
            # Keep a 24 ms safety lead before even very faint consonants,
            # plus at least 140 ms of buffered audio to ride out jitter.
            x = np.frombuffer(raw, dtype="<i2", count=2400).astype(np.int32)
            onset = np.flatnonzero(np.abs(x) > 16)
            if len(onset):
                cut = max(0, min(1440, int(onset[0]) - 576))
                raw = raw[2 * cut :]
        first = False
        yield raw
