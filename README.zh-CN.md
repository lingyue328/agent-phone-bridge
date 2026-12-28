# Agent Phone Bridge

这是一个能安装到自己 Agent 上的电话模块，提供 **标准 MCP 工具和电话 Skill**。Agent 准备电话、查询回执或撤销，操作者审核后由所选后端拨号。

## 接到你的 Agent

```sh
git clone https://github.com/lingyue328/agent-phone-bridge.git
cd agent-phone-bridge
./scripts/install.sh simulator
openclaw plugins install ./plugin
```

OpenClaw 安装后，在新会话里说「帮我准备一次模拟电话，号码 +12025550123，问问现在方便通话吗」。先用模拟测试，确认 Agent 能提交请求并读到回执，再接真实电话。

[Codex、Claude Code、自研 Agent 和完整模拟验收](docs/AGENT_INTEGRATION.md)

## 实际拨电话

有安卓手机和 Mac，走 **安卓 SIM＋Mac 蓝牙＋阿里云百炼**。安装、配对、填 Key 和拨第一通电话见[完整步骤](docs/MAC_ANDROID.md)。不需要配置 LiveKit。

如果已有 SIP 外呼中继，也可以选择 [LiveKit SIP](README.md#livekit-sip-backend)。两个后端共用模拟和审核流程。
