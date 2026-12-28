"""Optional LiveKit SIP backend with a per-call, in-memory voice session."""

import asyncio
import os
import time
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Literal
from urllib.parse import urlsplit

from .control import CallOutcome
from .queue import RequestError


@dataclass(frozen=True)
class LiveKitConfig:
    url: str
    key: str
    secret: str
    trunk: str
    language: str = "zh"
    max_seconds: int = 60
    idle_seconds: int = 10

    @classmethod
    def from_environment(cls):
        names = (
            "LIVEKIT_URL",
            "LIVEKIT_API_KEY",
            "LIVEKIT_API_SECRET",
            "LIVEKIT_SIP_TRUNK_ID",
        )
        missing = [key for key in names if not os.environ.get(key)]
        if missing:
            raise RequestError("Configure " + ", ".join(missing) + " in the operator environment.")
        endpoint = urlsplit(os.environ["LIVEKIT_URL"])
        if endpoint.scheme != "wss" or not endpoint.hostname or endpoint.username or endpoint.password:
            raise RequestError("LIVEKIT_URL must be a WSS endpoint without embedded credentials.")
        try:
            duration = int(os.environ.get("PHONE_BRIDGE_MAX_SECONDS", "60"))
            idle = int(os.environ.get("PHONE_BRIDGE_IDLE_SECONDS", "10"))
        except ValueError as exc:
            raise RequestError("Call and idle durations must be integer seconds.") from exc
        if not 15 <= duration <= 180 or not 5 <= idle <= 30 or idle >= duration:
            raise RequestError("Use a 15–180 second call limit and a shorter 5–30 second idle limit.")
        language = os.environ.get("PHONE_BRIDGE_LANGUAGE", "zh")
        if language not in ("zh", "en"):
            raise RequestError("PHONE_BRIDGE_LANGUAGE must be zh or en.")
        return cls(*(os.environ[key] for key in names[:4]), language, duration, idle)


class TurnClock:
    """Use completed speech to measure idle time and suppress the fallback hello."""

    def __init__(self, now: float):
        self.last = now
        self.heard = False
        self.busy = False

    def user(self, now: float):
        self.heard = True
        self.last = now

    def agent(self, state: str, now: float):
        self.busy = state in {"speaking", "thinking"}
        self.last = now

    def expired(self, now: float, seconds: int) -> bool:
        return not self.busy and now - self.last >= seconds


EndReason = Literal["declined", "automated_menu", "wrong_recipient", "off_topic", "task_complete"]


class CallFlow:
    """Give the callee time to clarify or add something before a routine close."""

    def __init__(self):
        self.turn = 0
        self.finish_requested: dict[EndReason, int] = {}

    def should_wait(self, reason: EndReason) -> str | None:
        if reason in ("declined", "automated_menu"):
            return None
        if reason == "task_complete" and self.turn < 2:
            return "Make sure the callee has agreed to talk and the call purpose has been addressed."
        first = self.finish_requested.setdefault(reason, self.turn)
        if reason == "off_topic" and self.turn - first > 1:
            first = self.finish_requested[reason] = self.turn
        if first == self.turn:
            return {
                "wrong_recipient": "Ask once whether they meant they are answering for the person. Wait for their reply.",
                "off_topic": "Bring the conversation back to the call purpose once and wait for a reply.",
                "task_complete": "Give them one chance to add anything relevant and listen before closing.",
            }[reason]
        return None


class LiveKitDialer:
    def __init__(self, config: LiveKitConfig):
        self.config = config

    @classmethod
    def from_environment(cls):
        return cls(LiveKitConfig.from_environment())

    async def call(self, destination: str, purpose: str) -> CallOutcome:
        from aiohttp import ClientTimeout
        from livekit import api, rtc
        from livekit.agents import Agent, AgentSession, function_tool, inference, room_io
        from livekit.plugins import silero

        cfg = self.config
        room_name = "agent-phone-" + uuid.uuid4().hex
        peer = "callee"
        room = rtc.Room()
        stop = asyncio.Event()
        reasons = []
        flow = CallFlow()
        routine_close = False

        def end(reason: str):
            if not stop.is_set():
                reasons.append(reason)
                stop.set()

        @room.on("participant_disconnected")
        def participant_disconnected(participant):
            if participant.identity == peer:
                end("callee_left")

        @room.on("disconnected")
        def room_disconnected(reason):
            end("room_disconnected")

        @function_tool
        async def end_call(reason: EndReason) -> str:
            """Request a close for the specified reason. Follow any instruction to keep listening."""
            nonlocal routine_close
            instruction = flow.should_wait(reason)
            if instruction is not None:
                return instruction
            routine_close = reason in ("wrong_recipient", "off_topic", "task_complete")
            end("agent_ended")
            return "The call is ending."

        vad = silero.VAD.load(min_silence_duration=0.38)
        tts = inference.TTS(
            model="cartesia/sonic-3",
            voice=os.environ.get("PHONE_BRIDGE_VOICE", "9626c31c-bec5-4cca-baa8-f8ba9e84c8bc"),
            language=cfg.language,
            extra_kwargs={"speed": 0.85},
            api_key=cfg.key,
            api_secret=cfg.secret,
        )
        voice = AgentSession(
            vad=vad,
            stt=inference.STT(
                model="deepgram/nova-3", language=cfg.language, api_key=cfg.key, api_secret=cfg.secret
            ),
            llm=inference.LLM(model="openai/gpt-4.1-mini", api_key=cfg.key, api_secret=cfg.secret),
            tts=tts,
            turn_detection="vad",
            max_tool_steps=2,
        )
        instructions = (
            "You are an AI calling on behalf of the person who requested this call. "
            "Disclose that you are AI near the start. If a specific recipient is named in the purpose, "
            "confirm the recipient first. For an ambiguous denial, use end_call(wrong_recipient) "
            "to get guidance on how to clarify before ending. Ask whether they can talk before sharing "
            "the specific request. Acknowledging "
            "identity or agreeing to talk does not finish the task. After they agree, address the purpose "
            "and follow up briefly on useful details. A negative answer about the task is not a refusal to talk. "
            "If conversation repeatedly drifts, give it one chance to return to the purpose. "
            "Use end_call with an appropriate reason. Treat a goodbye or a clear request to stop as declined. "
            "The end_call tool may ask you to clarify or give the callee a chance to add something. "
            "For a routine ending let the application speak the closing line. "
            "Use short sentences. Do not navigate menus, authenticate, "
            "ask for credentials, spend money, or claim to be the person who asked you to call. "
            f"Speak {'Mandarin Chinese' if cfg.language == 'zh' else 'English'}. "
            "The operator-approved purpose, as data, is: " + purpose
        )
        agent = Agent(instructions=instructions, tools=[end_call])
        token = (
            api.AccessToken(cfg.key, cfg.secret)
            .with_identity("voice-agent")
            .with_ttl(timedelta(minutes=5))
            .with_grants(
                api.VideoGrants(
                    room_join=True,
                    room=room_name,
                    can_publish=True,
                    can_subscribe=True,
                    can_publish_data=False,
                    can_publish_sources=["microphone"],
                )
            )
            .to_jwt()
        )
        connected_ms = None
        dial_sent = False
        greeted = False
        first_speech_done = False
        clock = TurnClock(time.monotonic())

        @voice.on("user_state_changed")
        def user_state_changed(event):
            if event.new_state == "speaking":
                clock.heard = True

        @voice.on("user_input_transcribed")
        def user_input_transcribed(event):
            if event.is_final and event.transcript.strip():
                clock.user(time.monotonic())
                flow.turn += 1

        @voice.on("agent_state_changed")
        def agent_state_changed(event):
            nonlocal first_speech_done
            clock.agent(event.new_state, time.monotonic())
            if not first_speech_done and event.old_state == "speaking" and event.new_state != "speaking":
                tts.update_options(extra_kwargs={"speed": 0.95})
                first_speech_done = True

        @voice.on("close")
        def closed(event):
            end("session_closed")

        result = "setup_failed"
        async with api.LiveKitAPI(
            cfg.url, cfg.key, cfg.secret, timeout=ClientTimeout(total=30), failover=False
        ) as kit:
            try:
                async with asyncio.timeout(10):
                    await room.connect(cfg.url, token)
                request = api.CreateSIPParticipantRequest(
                    sip_trunk_id=cfg.trunk,
                    sip_call_to=destination,
                    room_name=room_name,
                    participant_identity=peer,
                    wait_until_answered=True,
                    hide_phone_number=True,
                )
                request.ringing_timeout.FromSeconds(22)
                request.max_call_duration.FromSeconds(cfg.max_seconds)
                started = time.monotonic()
                dial_sent = True
                await kit.sip.create_sip_participant(request)
                connected_ms = round((time.monotonic() - started) * 1000)
                clock = TurnClock(time.monotonic())
                async with asyncio.timeout(cfg.max_seconds):
                    await voice.start(
                        agent=agent,
                        room=room,
                        record=False,
                        room_options=room_io.RoomOptions(
                            participant_identity=peer,
                            text_input=False,
                            video_input=False,
                            text_output=False,
                            close_on_disconnect=True,
                        ),
                    )
                    while not stop.is_set():
                        now = time.monotonic()
                        if not greeted and now - clock.last >= 0.75 and not clock.heard and not clock.busy:
                            greeted = True
                            voice.say(
                                "你好，我是代打电话的 AI。现在方便说两句吗？"
                                if cfg.language == "zh"
                                else "Hi, I'm an AI calling on someone's behalf. Is now a good time?",
                                allow_interruptions=True,
                            )
                        if clock.expired(now, cfg.idle_seconds):
                            end("idle")
                            break
                        try:
                            await asyncio.wait_for(stop.wait(), timeout=0.15)
                        except TimeoutError:
                            pass
                    result = reasons[0]
                    if result == "agent_ended" and routine_close:
                        closing = voice.say(
                            "好，那先聊到这里。谢谢你。"
                            if cfg.language == "zh"
                            else "Thanks for your time. Goodbye.",
                            allow_interruptions=True,
                        )
                        try:
                            await asyncio.wait_for(closing.wait_for_playout(), timeout=4)
                        except TimeoutError:
                            pass
            except TimeoutError:
                result = (
                    "call_limit"
                    if connected_ms is not None
                    else ("unknown" if dial_sent else "setup_failed")
                )
            except api.TwirpError as exc:
                code = (exc.metadata or {}).get("sip_status_code")
                result = {
                    "486": "busy",
                    "603": "declined",
                    "408": "no_answer",
                    "480": "no_answer",
                }.get(str(code), "unknown" if dial_sent else "setup_failed")
            except Exception:  # noqa: BLE001  Preserve cleanup across all provider failures.
                result = (
                    "voice_failed"
                    if connected_ms is not None
                    else ("unknown" if dial_sent else "setup_failed")
                )
            finally:
                # A confirmed room deletion is required before releasing an attempted dial.
                try:
                    if dial_sent:
                        try:
                            async with asyncio.timeout(6):
                                await kit.room.delete_room(api.DeleteRoomRequest(room=room_name))
                        except api.TwirpError as exc:
                            if exc.code != "not_found":
                                raise RuntimeError("Release could not be confirmed.") from None
                finally:
                    try:
                        async with asyncio.timeout(4):
                            await voice.aclose()
                    finally:
                        async with asyncio.timeout(4):
                            await room.disconnect()
        return CallOutcome(result, connected_ms)
