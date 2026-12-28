import base64
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from agent_phone_bridge.bailian import Bailian
from agent_phone_bridge.mac_bluetooth import (
    FRAME,
    Audio,
    MacBluetoothDialer,
    UnsafeCall,
    dialogue,
    exact_row,
    finish_owned,
)
from agent_phone_bridge.queue import RequestError

NUMBER = "+12025550123"


class SpeechSocket:
    def __init__(self, *events):
        self.events = iter(events)
        self.sent = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *unused):
        return False

    async def send(self, message):
        import json

        self.sent.append(message if isinstance(message, bytes) else json.loads(message))

    async def recv(self):
        import json

        event = next(self.events)
        if "header" in event:
            event["header"]["task_id"] = self.sent[0]["header"]["task_id"]
        return json.dumps(event)


class AudioBoundaryTests(unittest.IsolatedAsyncioTestCase):
    async def test_provider_event_sequences_and_calibrated_speech(self):
        cloud = Bailian("test-key", "ws-example")
        ready = [
            {"type": "session.created"},
            {"type": "session.updated", "session": {"voice": cloud.tts_session()["voice"]}},
        ]
        tts = SpeechSocket(
            *ready,
            {"type": "response.audio.delta", "delta": base64.b64encode(b"\x00\x10" * 1920).decode()},
            {"type": "response.audio.done"},
            {"type": "response.done", "response": {"status": "completed"}},
        )
        with patch.object(cloud, "connect", return_value=tts):
            pcm = b"".join([chunk async for chunk in cloud.speech("你好。", first=True)])
        self.assertEqual(len(pcm), 3840)
        self.assertEqual(tts.sent[0]["session"]["speech_rate"], 0.88)
        self.assertEqual(tts.sent[0]["session"]["language_type"], "Chinese")
        self.assertEqual(tts.sent[0]["session"]["sample_rate"], 24000)
        self.assertEqual(
            [event["type"] for event in tts.sent],
            ["session.update", "input_text_buffer.append", "input_text_buffer.commit"],
        )

        async def fixture():
            yield bytes(3200)

        asr = SpeechSocket(
            {"header": {"event": "task-started"}},
            {
                "header": {"event": "result-generated"},
                "payload": {
                    "output": {"sentence": {"sentence_id": 1, "sentence_end": True, "text": "你好"}}
                },
            },
            {"header": {"event": "task-finished"}},
        )
        with patch.object(cloud, "connect", return_value=asr):
            self.assertEqual(await cloud.transcribe(fixture()), "你好")
        self.assertEqual(
            asr.sent[0]["payload"]["parameters"],
            {
                "format": "pcm",
                "sample_rate": 16000,
                "vad_model": "near_meeting_16k",
                "language_hints": ["zh"],
                "max_sentence_silence": 650,
            },
        )
        self.assertEqual(asr.sent[0]["header"]["action"], "run-task")
        self.assertEqual(asr.sent[1], bytes(3200))
        self.assertEqual(asr.sent[2]["header"]["action"], "finish-task")

    async def test_auth_check_does_not_submit_an_inference(self):
        cloud = Bailian("test-key", "ws-example")
        hello = {"type": "session.created"}
        update = {"type": "session.updated", "session": {"voice": cloud.tts_session()["voice"]}}
        tts, asr = SpeechSocket(hello, update), SpeechSocket()
        with patch.object(cloud, "connect", side_effect=[tts, asr]):
            await cloud.check()
        self.assertEqual([e["type"] for e in tts.sent + asr.sent], ["session.update"])

    async def test_voice_over_20_ms_sco_frames(self):
        track = SimpleNamespace(adapter=None, write=AsyncMock(), output=b"")
        audio = Audio(track)

        async def fixture():
            yield b"\xff" * 17
            yield b"\x01" * (FRAME + 15)

        await audio.play(fixture())
        self.assertEqual([len(args.args[0]) for args in track.write.await_args_list], [FRAME, 32])
        self.assertEqual(track.write.await_args_list[0].args[0][:17], b"\xff" * 17)
        self.assertEqual(track.write.await_args_list[-1].args[0][-10:], b"\x01" * 10)


class CallBoundaryTests(unittest.IsolatedAsyncioTestCase):
    def adapter(self, rows):
        return SimpleNamespace(
            protocol=SimpleNamespace(
                ag_indicators=[
                    SimpleNamespace(indicator=SimpleNamespace(name=name), current_status=status)
                    for name, status in [("CALL", 1), ("CALL_SETUP", 0), ("CALL_HELD", 0)]
                ]
            ),
            address="example",
            call_attempted=True,
            owned_signature="owned",
            owned_call_id="call1",
            signature=lambda row: row.signature,
            call_info=AsyncMock(return_value=rows),
            hangup_owned=AsyncMock(),
            transport=SimpleNamespace(failure=None),
            acl_closed=False,
        )

    async def test_hangup_cannot_touch_an_unrelated_call(self):
        row = SimpleNamespace(number="+12025550124", direction=0, mode=0, multi_party=0, signature="owned")
        phone = self.adapter([row])
        with self.assertRaises(UnsafeCall):
            await finish_owned(phone, NUMBER)
        phone.hangup_owned.assert_not_awaited()

    async def test_hangup_cannot_touch_a_reused_sco_or_call_identity(self):
        row = SimpleNamespace(number=NUMBER, direction=0, mode=0, multi_party=0, signature="different")
        phone = self.adapter([row])
        with self.assertRaises(UnsafeCall):
            await exact_row(phone, NUMBER)

    async def test_model_failure_cannot_dial(self):
        provider = SimpleNamespace(turn=AsyncMock(side_effect=ValueError))
        dialer = MacBluetoothDialer(provider, "example", 60, 10)
        with patch("agent_phone_bridge.mac_bluetooth.exclusive_controller") as radio:
            self.assertEqual((await dialer.call(NUMBER, "verify")).result, "cloud_unavailable_before_dial")
            radio.assert_not_called()

    async def test_one_identity_reply_does_not_end_the_call(self):
        choices = [("再见。", True), ("那我核对一下，你是本人吗？", True), ("好的，再见。", True)]
        played = []

        async def voice(sentence, **_):
            yield sentence.encode()

        async def play(stream):
            played.append(b"".join([data async for data in stream]))

        async def greet(opening, _):
            played.append(opening)

        audio = SimpleNamespace(
            play=play,
            greet=greet,
            route=SimpleNamespace(radio_rate=16000),
            listen=AsyncMock(side_effect=["不是", "我确认了"]),
        )
        provider = SimpleNamespace(turn=AsyncMock(side_effect=choices), speech=voice)
        result = await dialogue(audio, provider, "核对身份再问事情", "你好", b"first", -100, 10)
        self.assertEqual(result, "conversation_ended")
        self.assertEqual(audio.listen.await_count, 2)
        self.assertTrue(played[0].endswith(b"first"))
        self.assertIn("核对".encode(), played[1])

    async def test_explicit_hangup_does_not_wait_for_the_model(self):
        async def voice(_):
            yield b"bye"

        audio = SimpleNamespace(
            play=AsyncMock(), greet=AsyncMock(), listen=AsyncMock(return_value="请挂断吧。")
        )
        provider = SimpleNamespace(turn=AsyncMock(), speech=voice)
        self.assertEqual(
            await dialogue(audio, provider, "check", "hello", b"first", -100, 10), "recipient_ended"
        )
        provider.turn.assert_not_awaited()
        audio.play.assert_not_awaited()

    def test_blank_workspace_stops_before_network(self):
        placeholder = "sk-" + "x" * 20
        with (
            patch.dict("os.environ", {"DASHSCOPE_API_KEY": placeholder, "DASHSCOPE_WORKSPACE_ID": ""}),
            self.assertRaises(RequestError),
        ):
            Bailian.from_environment()
