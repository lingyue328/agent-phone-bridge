# Agent Phone Bridge

一个给 AI 管家用的外呼 MCP 模块。管家准备目的和号码，由操作者在本机终端审核并拨出。支持查询回执、撤销待拨请求和处理回执中断。

## 先用模拟模式试一下

```sh
python3.11 -m venv .venv
. .venv/bin/activate
pip install .
agent-phone prepare 8a4d5626-cad4-498c-abe2-6e29331dd4a1 +12025550123 "试一下通话流程"
agent-phone approve 8a4d5626-cad4-498c-abe2-6e29331dd4a1
```

在终端输入 `CALL` 后，结果为 `simulated`。模拟模式不接触手机、不请求云模型。把 `agent-phone-mcp` 的绝对路径加入管家的 stdio MCP 配置，即可调用 `phone_prepare`、`phone_status` 和 `phone_cancel`。完整配置示例见 [README](README.md)。

## 实际拨电话

公开版实拨走 **LiveKit SIP**。你需要一个可用的 LiveKit Cloud 项目，以及一条能拨到目标地区的外呼 SIP 中继。先在 LiveKit 配好中继，再在运行拨号命令的终端配置下面四项。 [LiveKit 外呼配置](https://docs.livekit.io/telephony/making-calls/outbound-calls/)

| 环境变量 | 填什么 |
| --- | --- |
| `LIVEKIT_URL` | LiveKit Cloud 项目的 WebSocket 地址，以 `wss://` 开头 |
| `LIVEKIT_API_KEY` | 同一个项目的 API Key |
| `LIVEKIT_API_SECRET` | 与 API Key 对应的 API Secret |
| `LIVEKIT_SIP_TRUNK_ID` | LiveKit 里已配置的外呼中继 ID |

三个模型都通过 **LiveKit Inference** 调用，共用上述 LiveKit 项目凭据。 [Inference 认证说明](https://docs.livekit.io/agents/models/inference/#authentication)

| 环节 | 内置模型 | 可调项 |
| --- | --- | --- |
| 语音识别（STT） | Deepgram `deepgram/nova-3` | `PHONE_BRIDGE_LANGUAGE`，`zh` 或 `en` |
| 对话（LLM） | OpenAI `openai/gpt-4.1-mini` | 当前版本在代码中指定 |
| 语音合成（TTS） | Cartesia `cartesia/sonic-3` | `PHONE_BRIDGE_VOICE` 选择 Cartesia 音色，省略时使用内置音色 |

**阿里云和茉兔适用于哪种部署？** 安卓手机 SIM 加 Mac 蓝牙的部署可以使用阿里云百炼 API Key、`qwen3-tts-flash-realtime` 和音色 `Momo`。公开版自带 Cartesia 合成适配器，目前加入 `DASHSCOPE_API_KEY` 或把音色写成 `Momo` 都无法切换到百炼。要用茉兔，公开版需要另接 [百炼实时语音合成接口](https://help.aliyun.com/zh/model-studio/qwen-tts-realtime-client-events)。

安装 `pip install '.[sip]'`。可参考 [.env.example](.env.example) 在本机创建私有的 `.env`，填好后在运营者终端运行：

```sh
set -a
. ./.env
set +a
agent-phone approve "<请求编号>" --backend livekit
```

程序读取环境变量，需要先加载 `.env`。真实凭据保存在本机，由拨号终端使用。模拟模式和准备请求的 MCP 服务均可在无云密钥的情况下运行。实拨涉及 SIP 和模型服务计费。

接通后先听，首句以较慢的语速播放。身份或来意有疑问时先澄清，任务问完时给对方补充的机会，明确拒绝时及时收尾。默认支持中文和英文、插话、静默结束及每通 60 秒的时长上限。

本版本的真实外呼适配器走 SIP。手机 SIM 的蓝牙免提接入需要另写适配器，可复用现有 MCP 工具和审批流程。SIP 适配器通过模拟服务端和实际 SDK 的联调，真实运营商的双向音质需要使用你自己的线路验收。
