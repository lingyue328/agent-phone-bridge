# Agent Phone Bridge

[中文快速开始](README.zh-CN.md)

Give an MCP agent a way to request an outbound phone call, with local review before dialing. Start with the offline simulator. For live calls, install the optional LiveKit SIP backend and use your own outbound trunk.

## Try it locally

Requires Python 3.11 or later on Linux or macOS.

```sh
python3.11 -m venv .venv
. .venv/bin/activate
pip install .
agent-phone prepare 8a4d5626-cad4-498c-abe2-6e29331dd4a1 +12025550123 "Check whether this time works"
agent-phone approve 8a4d5626-cad4-498c-abe2-6e29331dd4a1
agent-phone status 8a4d5626-cad4-498c-abe2-6e29331dd4a1
```

Type `CALL` at the terminal prompt. This example uses the simulator and finishes with `simulated`. Use a new UUID for each new request and reuse it when retrying the same submission.

## Connect an agent

Add a stdio MCP server in your client using the absolute path to the installed executable. For example:

```json
{
  "mcpServers": {
    "phone": {
      "command": "/path/to/agent-phone-bridge/.venv/bin/agent-phone-mcp"
    }
  }
}
```

Ask the agent to prepare a call with the destination and purpose. It should report the request ID and `pending` state. The operator reviews and approves the request in a terminal. The agent can check the receipt or cancel a pending request.

| Tool | Action |
| --- | --- |
| `phone_prepare` | Stage one call with an E.164 destination, a specific purpose and a stable request UUID |
| `phone_status` | Inspect the state and timing without returning the destination or purpose |
| `phone_cancel` | Clear a pending request before it is approved |

Run the terminal and the MCP server against the same state directory. Set `PHONE_BRIDGE_STATE` if you need a different directory from the default `~/.local/state/agent-phone-bridge`. If your agent can run arbitrary shell commands as the operator, isolate the MCP process and its state from that shell before enabling live calls. The terminal prompt assumes the operator controls that terminal.

## Place a live call

1. Install the SIP extra with `pip install '.[sip]'`.
2. Set up an [outbound LiveKit SIP trunk](https://docs.livekit.io/telephony/making-calls/outbound-calls/) with a provider that serves your destination. You also need a [LiveKit Cloud project with Inference](https://docs.livekit.io/agents/models/inference/#authentication).
3. Set the four environment variables below in the operator terminal. Use [.env.example](.env.example) as a template for a private `.env`. The CLI reads its process environment, so load that file before running the command.

| Required variable | Where to get it |
| --- | --- |
| `LIVEKIT_URL` | The project's `wss://` URL |
| `LIVEKIT_API_KEY` | A LiveKit Cloud API key for that project |
| `LIVEKIT_API_SECRET` | The API secret paired with the key |
| `LIVEKIT_SIP_TRUNK_ID` | The configured outbound trunk's ID in LiveKit |

The models share the LiveKit Cloud credentials through LiveKit Inference.

| Stage | Model | Configurable options |
| --- | --- | --- |
| Speech recognition | `deepgram/nova-3` | `PHONE_BRIDGE_LANGUAGE=zh` or `en` |
| Dialogue | `openai/gpt-4.1-mini` | Selected in code |
| Speech synthesis | `cartesia/sonic-3` | Set `PHONE_BRIDGE_VOICE` to a Cartesia voice ID or use the built-in voice |

The included backend uses Cartesia. Alibaba Cloud's `qwen3-tts-flash-realtime` model and `Momo` voice are available through a separate [DashScope API](https://help.aliyun.com/zh/model-studio/qwen-tts-realtime-client-events) and would require an additional TTS adapter. The simulator and MCP staging tools run without cloud credentials.

```sh
set -a
. ./.env
set +a
agent-phone approve "<request-id>" --backend livekit
```

Review the displayed destination and purpose before typing `CALL`.

The SIP backend waits for a confirmed answer, then opens a call-scoped voice session. It listens for the recipient and uses a slower tempo for the first utterance. It gives the recipient a chance to clarify their identity, get back on topic, or add useful details before a routine goodbye. It supports interruptions and ends on timeout, a disconnect, or a clear request to stop. The default limit is 60 seconds after answering, with a 10-second idle window. Configure Mandarin or English with `PHONE_BRIDGE_LANGUAGE`. SIP and model usage are billed by your providers.

The number and purpose are held in the private local queue while approval is pending. The receipt keeps the request ID, state, outcome and timing. The stock adapter sends audio and task context to its configured services and disables LiveKit recording. Review those providers' data handling before using sensitive information. No private conversation memory is loaded. The module does not retain an audio file or transcript.

A receipt such as `agent_ended` or `callee_left` describes how a call ended. It does not certify the requested task was completed. If a worker stops and the request stays `running`, verify the call has ended at your provider, then run `agent-phone resolve <request-id>`. Requests are never redialed automatically.

## Add a backend

Implement the asynchronous `Dialer.call(destination, purpose)` protocol in [control.py](src/agent_phone_bridge/control.py). Return `CallOutcome` only after the attempt has stopped and release is confirmed. Leave an uncertain attempt for operator review. Keep credentials in the backend process and let the queue own authorization and deduplication.

The first release includes the simulator and SIP adapter. A Bluetooth phone transport can be added behind the same interface. The SIP adapter has been exercised against an emulated provider with the installed SDK. Live SIP carrier audio still needs verification with the operator's trunk.

The architecture uses the official [MCP Python SDK](https://py.sdk.modelcontextprotocol.io/) and [LiveKit Agents](https://github.com/livekit/agents). [Pipecat](https://github.com/pipecat-ai/pipecat) is useful background on separating transport, turn detection and model providers.

## Development

```sh
pip install '.[sip]'
python -m unittest discover -s tests -v
```

See [operator setup and recovery](docs/PRODUCTION_DEPLOYMENT.md) for local installation and cleanup.
