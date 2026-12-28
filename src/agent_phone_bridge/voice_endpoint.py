"""Tuned pickup timing and receive-side detection for 20 ms telephone audio."""

import audioop
import re
from collections import deque

MIN_VOICE_FRAMES = 8
INTRO_FRAMES = 11
PICKUP_SECONDS = 0.62


class Background:
    """Detect a quiet, steady floor without altering the signal passed to ASR."""

    def __init__(self):
        self.history = deque(maxlen=7)
        self.level = 0
        self.hiss = False
        self.tone_edges = 0

    def steady(self, frame, level):
        crossings = audioop.cross(frame, 2)
        self.history.append((level, crossings))
        if level < 28:
            self.level = 0
            return False
        if len(self.history) == 7:
            levels = sorted(x for x, _ in self.history)
            edges = [x for _, x in self.history]
            hiss = min(edges) >= 46
            tone = min(edges) > 0 and max(edges) - min(edges) <= 3
            # Broadband floor or low, nearly periodic hum. Avoid classifying
            # loud speech, transients, or ordinary modulated vowels as noise.
            if (
                38 <= levels[3] <= 320
                and levels[5] <= levels[1] * 1.23
                and (hiss or (tone and levels[-1] <= levels[0] * 1.07))
            ):
                self.level = levels[3]
                self.hiss = hiss
                self.tone_edges = edges[-1]
        return bool(
            self.level
            and level <= self.level * 1.35
            and ((crossings >= 42) if self.hiss else abs(crossings - self.tone_edges) <= 3)
        )


class Endpoint:
    """20 ms frames. Keep the onset, allow brief pauses and require sustained barge-in."""

    def __init__(self):
        self.lead = deque(maxlen=14)
        self.data = []
        self.noise = 14
        self.background = Background()
        self.hits = self.gap = 0
        self.last_voice = 0
        self.needed = MIN_VOICE_FRAMES

    def feed(self, frame, speaking, now, *, preview_at=12, min_voice=MIN_VOICE_FRAMES):
        rms = audioop.rms(frame, 2)
        steady = self.background.steady(frame, rms)
        loud = not steady and rms >= max(130 if speaking else 54, self.noise * 3)
        if not self.data:
            self.lead.append(frame)
            if not loud and not steady:
                self.noise = 0.94 * self.noise + 0.06 * min(rms, 180)
            self.hits = self.hits + 1 if loud else max(0, self.hits - 2)
            if self.hits >= (7 if speaking else 4):
                self.needed = min_voice
                self.data = list(self.lead)
                self.lead.clear()
                self.last_voice = now
                self.gap = 0
                return "start", None
        else:
            self.data.append(frame)
            if loud:
                self.last_voice = now
                self.hits += 1
                self.gap = 0
            else:
                self.gap += 1
            # Verify continuous speech in bounded pieces, without speaking over it.
            if len(self.data) >= 280 and self.gap < 12:
                chunk = b"".join(self.data)
                self.data.clear()
                self.hits = 0
                return "segment", chunk
            if self.gap == preview_at and self.hits >= self.needed:
                return "preview", b"".join(self.data)
            if self.gap >= 19:
                result = b"".join(self.data) if self.hits >= self.needed else None
                self.data.clear()
                self.hits = 0
                return "end", result
        return None, None


def normalized(text):
    return re.sub(r"\W+", "", text)


def is_stop(words):
    # Use a complete instruction only. Mentions, corrections and negations
    # must never be enough to release a call.
    return bool(
        re.fullmatch(
            r"(?:好[的啦了]?|行|嗯|谢谢|那就|那)?(?:请你?|麻烦你?|你|我|我要)?(?:帮我)?"
            r"(?:先|现在|直接|马上|可以|就){0,2}(?:把(?:这个)?电话)?"
            r"(?:挂(?:断|掉)(?:电话|通话)?|挂电话|挂了|挂吧|结束(?:这次|本次)?通话|再见|拜拜)"
            r"(?:了)?(?:吧|啦|啊|呀|哦|哈)?(?:再见|拜拜)?",
            normalized(words),
        )
    )


def parts(text):
    """Keep ordinary answers intact. Split only unusually long replies."""
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        raise RuntimeError("no_answer")
    while len(text) > 48:
        stops = [m.end() for m in re.finditer(r"[，。？！、；：,!?]", text[:48]) if m.end() >= 16]
        cut = stops[-1] if stops else 48
        yield text[:cut]
        text = text[cut:].lstrip()
    if text:
        yield text
