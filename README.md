# Agent Phone Bridge

[中文快速开始](README.zh-CN.md)

Install outbound calling as an Agent Plugins bundle or through standard stdio MCP. The bundle includes a phone Skill and exposes tools for preparing a call, reading its receipt, and cancelling pending requests. The operator reviews the number and purpose in a local terminal before dialing.

## Install in your agent

On macOS or Linux with Python 3.11 installed:

```sh
git clone https://github.com/lingyue328/agent-phone-bridge.git
cd agent-phone-bridge
./scripts/install.sh simulator
openclaw plugins install ./plugin
```

The installer prints the absolute CLI and MCP executable paths. OpenClaw versions with [Agent Plugins bundle support](https://docs.openclaw.ai/plugins/bundles) load the Skill and tools in a new session. OpenClaw's `plugins inspect agent-phone-bridge` shows the installed bundle. Other MCP hosts can use the printed MCP executable directly:

```sh
codex mcp add phone -- /absolute/path/bin/agent-phone-mcp
claude mcp add --transport stdio phone -- /absolute/path/bin/agent-phone-mcp
```

For clients using a `mcpServers` config:

```json
{
  "mcpServers": {
    "phone": {
      "command": "/absolute/path/bin/agent-phone-mcp"
    }
  }
}
```

Custom agents can connect any MCP SDK over stdio and discover the tools via `tools/list`. See the [optional phone Skill](plugin/skills/agent-phone-bridge/SKILL.md) and [integration examples in Chinese](docs/AGENT_INTEGRATION.md).

| Tool | Action |
| --- | --- |
| `phone_prepare` | Stage one call with an E.164 number, purpose and stable request UUID |
| `phone_status` | Read the request's state, outcome and available timing |
| `phone_cancel` | Withdraw a pending request before approval |

## Verify with a dry run

Ask your agent to prepare a call to `+12025550123` to ask whether now is a good time to talk. It should return the request ID and state `pending`. With the default installation path, run:

```sh
"$HOME/.local/share/agent-phone-bridge/venv/bin/agent-phone" approve '<request-id>' --backend simulator
```

Type `CALL`, then ask your agent to read the receipt for the same ID. It should show `finished` and `simulated`. The simulator does not use a phone or cloud model. The receipt describes the outcome of the call attempt and omits audio and transcripts.

Run the operator CLI and the MCP server on the same machine as the same account. Both use `~/.local/state/agent-phone-bridge` by default, or the same `PHONE_BRIDGE_STATE` if configured explicitly. On a remote host or container, use an existing trusted connection to launch the MCP executable on the operator's machine. Give only trusted agent sessions access to your call queue. If the agent can run arbitrary shell commands as the operator, isolate its shell before enabling live calls.

## Place a live call with an Android SIM and Mac

Choose the `mac-bluetooth` backend. It dials through the paired Android's SIM and uses the Beijing Alibaba Cloud Model Studio APIs for recognition, dialogue, and synthesis. This backend does not require LiveKit. [Install, pair and set your API Key](docs/MAC_ANDROID.en.md)

## LiveKit SIP backend

1. Run `./scripts/install.sh sip` and activate the printed installation environment. If you already have a separate virtual environment, install with `pip install '.[sip]'` there.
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
| Speech synthesis | `cartesia/sonic-3` | Selected in code |

The simulator and MCP staging tools run without cloud credentials.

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

The simulator, Mac Bluetooth and LiveKit SIP backends use the same operator review and receipt flow.

The architecture uses the official [MCP Python SDK](https://py.sdk.modelcontextprotocol.io/) and [LiveKit Agents](https://github.com/livekit/agents). [Pipecat](https://github.com/pipecat-ai/pipecat) is useful background on separating transport, turn detection and model providers.

## Development

```sh
pip install '.[sip,mac]'
python -m unittest discover -s tests -v
```

See [operator setup and recovery](docs/PRODUCTION_DEPLOYMENT.md) for local installation and cleanup.
