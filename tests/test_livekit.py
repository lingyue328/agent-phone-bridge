import asyncio
import importlib.util
import secrets
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from agent_phone_bridge.livekit import LiveKitConfig, LiveKitDialer


class Emitter:
    def __init__(self):
        self.handlers = {}

    def on(self, event):
        def register(callback):
            self.handlers[event] = callback
            return callback

        return register


@unittest.skipUnless(importlib.util.find_spec("livekit"), "Install the sip extra")
class SipAdapter(unittest.IsolatedAsyncioTestCase):
    async def provider_run(self, failure=None, release_failure=False):
        from livekit import api, rtc
        from livekit.agents import inference
        from livekit.plugins import silero

        config = LiveKitConfig("wss://sip.example.invalid", "test", secrets.token_hex(24), "test")
        room = Emitter()
        room.connect = AsyncMock()
        room.disconnect = AsyncMock()
        voice = Emitter()
        voice.aclose = AsyncMock()

        async def start(**kwargs):
            self.assertEqual(backend.sip.create_sip_participant.await_count, 1)
            self.assertFalse(kwargs["record"])
            self.assertEqual(kwargs["room_options"].participant_identity, "callee")
            self.assertFalse(kwargs["room_options"].text_output)
            voice.handlers["user_state_changed"](SimpleNamespace(new_state="speaking"))
            voice.handlers["user_input_transcribed"](SimpleNamespace(is_final=True, transcript="Hello"))
            for _ in range(2):
                voice.handlers["agent_state_changed"](
                    SimpleNamespace(old_state="speaking", new_state="listening")
                )
            room.handlers["participant_disconnected"](SimpleNamespace(identity="unrelated"))
            asyncio.get_running_loop().call_soon(
                room.handlers["participant_disconnected"], SimpleNamespace(identity="callee")
            )

        voice.start = AsyncMock(side_effect=start)
        backend = SimpleNamespace(
            sip=SimpleNamespace(create_sip_participant=AsyncMock(side_effect=failure)),
            room=SimpleNamespace(
                delete_room=AsyncMock(side_effect=TimeoutError if release_failure else None)
            ),
        )
        gateway = AsyncMock()
        gateway.__aenter__.return_value = backend
        with (
            patch.object(api, "LiveKitAPI", return_value=gateway) as transport,
            patch.object(rtc, "Room", return_value=room),
            patch("livekit.agents.AgentSession", return_value=voice),
            patch("livekit.agents.Agent"),
            patch.object(inference, "STT"),
            patch.object(inference, "LLM"),
            patch.object(inference, "TTS") as tts,
            patch.object(silero.VAD, "load"),
        ):
            if release_failure:
                with self.assertRaises(TimeoutError):
                    await LiveKitDialer(config).call("+12025550123", "A synthetic purpose")
                result = None
            else:
                result = await LiveKitDialer(config).call("+12025550123", "A synthetic purpose")
            self.assertFalse(transport.call_args.kwargs["failover"])
            self.assertEqual(tts.call_args.kwargs["extra_kwargs"], {"speed": 0.85})
            if failure is None:
                tts.return_value.update_options.assert_called_once_with(extra_kwargs={"speed": 0.95})
            else:
                tts.return_value.update_options.assert_not_called()
        room.disconnect.assert_awaited_once()
        backend.room.delete_room.assert_awaited_once()
        voice.aclose.assert_awaited_once()
        backend.sip.create_sip_participant.assert_awaited_once()
        request = backend.sip.create_sip_participant.await_args.args[0]
        self.assertTrue(request.wait_until_answered)
        self.assertEqual(request.max_call_duration.seconds, 60)
        self.assertEqual(request.room_name, backend.room.delete_room.await_args.args[0].room)
        self.assertNotIn("+12025550123", request.participant_identity)
        return result, voice.start.await_count

    async def test_connect_voice_after_answer_and_confirm_release(self):
        outcome, started = await self.provider_run()
        self.assertEqual((outcome.result, started), ("callee_left", 1))
        self.assertGreaterEqual(outcome.answer_ms, 0)

    async def test_timeout_never_starts_voice_or_redials(self):
        outcome, started = await self.provider_run(failure=TimeoutError)
        self.assertEqual((outcome.result, started), ("unknown", 0))
        self.assertIsNone(outcome.answer_ms)

    async def test_unconfirmed_release_keeps_runner_from_finishing(self):
        outcome, started = await self.provider_run(release_failure=True)
        self.assertEqual((outcome, started), (None, 1))
