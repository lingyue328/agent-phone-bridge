"""Backend contract and one-attempt dispatch."""

import asyncio
import time
from dataclasses import dataclass
from typing import Protocol

from .queue import Queue


@dataclass(frozen=True)
class CallOutcome:
    result: str
    answer_ms: int | None = None


class Dialer(Protocol):
    async def call(self, destination: str, purpose: str) -> CallOutcome: ...


class Simulator:
    """A deterministic transport with no network or audio devices."""

    async def call(self, destination: str, purpose: str) -> CallOutcome:
        await asyncio.sleep(0)
        return CallOutcome("simulated")


async def dispatch(queue: Queue, request_id: str, backend: Dialer) -> dict:
    destination, purpose = queue.claim(request_id)
    started = time.monotonic()
    outcome = await backend.call(destination, purpose)
    queue.finish(request_id, outcome.result, round((time.monotonic() - started) * 1000), outcome.answer_ms)
    return queue.status(request_id)
