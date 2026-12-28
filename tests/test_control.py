import asyncio
import tempfile
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from agent_phone_bridge.control import Simulator, dispatch
from agent_phone_bridge.livekit import CallFlow, TurnClock
from agent_phone_bridge.queue import Queue, RequestError


class Calls(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.queue = Queue(Path(sandbox.name) / "state")
        self.id = str(uuid.uuid4())
        self.number = "+12025550123"

    def prepare(self, request_id=None):
        return self.queue.prepare(request_id or self.id, self.number, "A synthetic test")

    async def test_one_attempt_and_minimal_receipt(self):
        self.assertEqual(self.prepare(), self.prepare())
        with self.assertRaises(RequestError):
            self.queue.prepare(self.id, self.number, "A different purpose")
        self.assertEqual(self.queue.review(self.id)[0], self.number)
        result = await dispatch(self.queue, self.id, Simulator())
        self.assertEqual((result["state"], result["result"]), ("finished", "simulated"))
        with self.assertRaises(RequestError):
            await dispatch(self.queue, self.id, Simulator())
        self.assertNotIn(self.number, str(result))
        self.assertNotIn(b"A synthetic test", (self.queue.directory / "calls.sqlite3").read_bytes())

    async def test_lost_receipt_does_not_retry_or_unlock_the_line(self):
        class Uncertain:
            async def call(self, destination, purpose):
                raise TimeoutError()

        self.prepare()
        with self.assertRaises(TimeoutError):
            await dispatch(self.queue, self.id, Uncertain())
        self.assertEqual(self.queue.status(self.id)["state"], "running")
        other = self.prepare(str(uuid.uuid4()))
        with self.assertRaises(RequestError):
            self.queue.claim(other["id"])
        self.assertEqual(self.queue.resolve(self.id)["result"], "unknown")
        self.assertEqual((await dispatch(self.queue, other["id"], Simulator()))["result"], "simulated")

    def test_reject_invalid_expired_and_cancelled_requests(self):
        with self.assertRaises(RequestError):
            self.queue.prepare(self.id, "000", "Short code")
        with self.assertRaises(RequestError):
            self.queue.prepare(self.id, self.number, "Unsafe terminal escape\x1b")
        with patch("agent_phone_bridge.queue.time.time", return_value=1000):
            self.prepare()
        with patch("agent_phone_bridge.queue.time.time", return_value=1601):
            self.assertEqual(self.queue.status(self.id)["state"], "expired")
            with self.assertRaises(RequestError):
                self.queue.claim(self.id)
        other = self.prepare(str(uuid.uuid4()))
        self.assertEqual(self.queue.cancel(other["id"])["state"], "cancelled")
        with self.assertRaises(RequestError):
            self.queue.claim(other["id"])

    async def test_two_workers_cannot_claim_the_same_request(self):
        self.prepare()

        def claim():
            try:
                self.queue.claim(self.id)
                return True
            except RequestError:
                return False

        loop = asyncio.get_running_loop()
        with ThreadPoolExecutor(max_workers=2) as workers:
            attempts = await asyncio.gather(*(loop.run_in_executor(workers, claim) for _ in range(2)))
        self.assertEqual(sum(attempts), 1)

    def test_idle_clock_waits_for_agent_playback_and_committed_speech(self):
        clock = TurnClock(0)
        clock.agent("speaking", 0.7)
        self.assertFalse(clock.expired(30, 10))
        clock.agent("listening", 30)
        self.assertFalse(clock.expired(39, 10))
        clock.user(39)
        self.assertTrue(clock.heard)
        self.assertFalse(clock.expired(40, 10))
        self.assertTrue(clock.expired(49, 10))

    def test_answering_identity_alone_does_not_finish_a_call(self):
        flow = CallFlow()
        flow.turn = 1
        self.assertIn("call purpose", flow.should_wait("task_complete"))
        flow.turn = 2
        self.assertIn("chance", flow.should_wait("task_complete"))
        self.assertIsNotNone(flow.should_wait("task_complete"))
        flow.turn = 3
        self.assertIsNone(flow.should_wait("task_complete"))

    def test_first_denial_and_first_tangent_get_a_chance_to_clarify(self):
        flow = CallFlow()
        flow.turn = 1
        self.assertIn("Ask once", flow.should_wait("wrong_recipient"))
        self.assertIn("Bring the conversation back", flow.should_wait("off_topic"))
        self.assertIsNone(flow.should_wait("declined"))
        flow.turn = 2
        self.assertIsNone(flow.should_wait("wrong_recipient"))
        self.assertIsNone(flow.should_wait("off_topic"))
        flow.turn = 5
        self.assertIsNotNone(flow.should_wait("off_topic"))
