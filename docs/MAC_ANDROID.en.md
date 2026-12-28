# Android SIM calls with Mac Bluetooth

Use your Android's voice SIM to dial, built-in Mac Bluetooth for HFP call audio, and your own Alibaba Cloud Model Studio workspace for speech recognition, chat, and synthesis. No LiveKit project, SIP trunk, or local model is required for this path.

## Install

Use a Mac with a controller supported by [AI Caller's native Bluetooth runtime](https://github.com/lzsnolimit/ai-caller/tree/312e6dad79655f6e538c914c399475a2cdec4555/server/mac/native) and an Android with an active voice SIM. Install [Homebrew](https://brew.sh/), then run:

```sh
xcode-select --install
brew install python@3.11 blueutil
git clone https://github.com/lingyue328/agent-phone-bridge.git
cd agent-phone-bridge
PHONE_BRIDGE_PYTHON="$(brew --prefix python@3.11)/bin/python3.11" ./scripts/install.sh mac
. "${XDG_DATA_HOME:-$HOME/.local/share}/agent-phone-bridge/venv/bin/activate"
agent-phone setup-mac
```

Wait for the Command Line Tools installation before proceeding. Grant your terminal Bluetooth access under System Settings → Privacy & Security → Bluetooth if prompted. Setup downloads and builds the pinned AI Caller Bluetooth component separately under your private local data directory. See its separate [license](https://github.com/lzsnolimit/ai-caller/blob/312e6dad79655f6e538c914c399475a2cdec4555/LICENSE).

## Pair the phone

Turn on Bluetooth on both devices. On Android, find its Bluetooth device address under About phone or by searching Settings. Leave its Bluetooth settings page open. Disconnect active Mac Bluetooth accessories and any other native Bluetooth gateways first. Use built-in or wired input. While the program owns the controller, macOS Bluetooth is temporarily unavailable and restored on exit.

```sh
cp -n .env.example .env
chmod 600 .env
open -e .env
```

Set `PHONE_BRIDGE_ANDROID_ADDRESS` to your Android's Bluetooth address. Load the file in your operator terminal, then pair.

```sh
set -a
. ./.env
set +a
agent-phone pair-mac
agent-phone check-mac
```

Accept pairing on the phone and type the digits at the terminal only when the numbers match. The runtime stores the pairing locally. This pairing can replace an existing macOS system pairing with the same phone. `android_hfp: authenticated_idle` confirms an encrypted HFP connection and an idle phone. `wideband_negotiation: true` means both peers support codec negotiation. The codec is selected when call audio connects. This command does not dial. If Bluetooth remains off after a forced exit, enable it in System Settings.

## Configure Model Studio

Open [Alibaba Cloud Model Studio](https://bailian.console.aliyun.com/), select China (Beijing), and create a Key in your workspace. In your private `.env`, put the Key in `DASHSCOPE_API_KEY` and that workspace's `ws-` ID in `DASHSCOPE_WORKSPACE_ID`. The key needs access to `qwen-audio-3.1-asr-flash-streaming`, `qwen-plus`, and `qwen3-tts-flash-realtime`. [Official Key instructions](https://help.aliyun.com/en/model-studio/get-api-key/)

```sh
set -a
. ./.env
set +a
agent-phone check-bailian
```

The check opens both speech sockets and configures the synthesis session without submitting audio or text. Check recognition and chat model access and remaining free quota in the Model Studio console. Keep the Key in the operator's environment and out of the MCP configuration.

## Place a test call

Use another phone you own or a consenting tester. Replace the example placeholder with the full E.164 number.

```sh
request_id="$(uuidgen)"
agent-phone prepare "$request_id" '<number including country code>' 'Ask if now is a good time to talk'
agent-phone approve "$request_id" --backend mac-bluetooth
agent-phone status "$request_id"
```

You can also approve a request prepared by the MCP server, using its existing ID. Read back the number and purpose before typing `CALL`. Set a default voice SIM on a dual-SIM device so Android can dial without prompting. Test the first sentence, two-way audio, and hangup. The default limit is 60 seconds after answer with a 10-second idle window. Set `PHONE_BRIDGE_MAX_SECONDS` and `PHONE_BRIDGE_IDLE_SECONDS` in your private environment to change them. Bluetooth prefers mSBC wideband at 16 kHz and falls back to CVSD at 8 kHz with legacy phones. The terminal shows the codec and rate selected for each call. The synthesizer generates 24 kHz speech. The carrier also affects what the recipient hears.

Call audio, task context, and conversation text are processed by Model Studio. Obtain any required consent before use. No audio or transcript is retained by the module. SIM calls and model inference can be billed separately. A receipt describes how a call ended. When it stays `running`, confirm on the Android that the call ended and run `agent-phone resolve <request-id>`. There is no automatic redial.

## Call defaults

The Mac backend uses the tuned Mandarin audio pipeline. Synthesis produces 24 kHz audio. The greeting normally starts after about 620 ms from confirmed answer and at least 220 ms of Bluetooth audio. Opening phrases are lengthened only where needed, retaining pitch and natural pauses. The pipeline uses the tuned telephone filtering, volume leveling, hiss reduction and echo cancellation. Normal end-of-speech detection uses about 380 ms of quiet. The defaults are a 10-second idle window and a 60-second limit after answer.

The standalone installation uses Model Studio for recognition and dialogue. Cloud models and network conditions can change answers and response times. Before changing defaults, compare the same audio for greeting, normal conversation, quiet speech, background noise and hangup.
