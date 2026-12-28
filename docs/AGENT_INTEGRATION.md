# 给自己的 Agent 安装电话模块

Agent 通过标准 MCP 准备外呼、查询回执或撤销请求。拨号电脑根据你选的后端去连接安卓手机或 SIP 线路。使用真实电话前，操作者在本地终端审核号码和目的。

## 安装和接入

在 Agent 主机安装 Python 3.11，然后运行：

```sh
git clone https://github.com/lingyue328/agent-phone-bridge.git
cd agent-phone-bridge
./scripts/install.sh simulator
```

模拟后端不需要手机或 API Key。安装程序会打印 `agent-phone` 和 `agent-phone-mcp` 的绝对路径，默认在 `~/.local/share/agent-phone-bridge/venv/bin/`。如果设过 `XDG_DATA_HOME`，以打印的路径为准。

### OpenClaw

打开本仓库目录，安装标准 Agent Plugins 插件包：

```sh
openclaw plugins install ./plugin
openclaw plugins inspect agent-phone-bridge
```

也可从 [GitHub Releases](https://github.com/lingyue328/agent-phone-bridge/releases) 下载插件包，将安装命令中的 `./plugin` 换成下载的 `.tar.gz`。

插件内的 Skill 与 MCP 一起加载。在支持 [Agent Plugins 插件包](https://docs.openclaw.ai/plugins/bundles) 的版本上，新会话可使用电话工具。Agent 和操作者应以同一本机用户运行，使用同一个状态目录。使用自定义 `XDG_DATA_HOME` 时，如果 Agent 的启动环境没有继承它，请使用安装时打印的绝对路径注册 MCP 服务。也可以只注册 MCP 服务：

```sh
openclaw mcp add phone --command /absolute/path/bin/agent-phone-mcp
openclaw mcp doctor phone --probe
```

### Codex、Claude Code 或其他支持 stdio MCP 的 Agent

把下列示例中的路径替换为安装程序打印的 MCP 路径，再选择对应客户端。

```sh
codex mcp add phone -- /absolute/path/bin/agent-phone-mcp
claude mcp add --transport stdio phone -- /absolute/path/bin/agent-phone-mcp
```

对使用 `mcpServers` 配置的客户端：

```json
{
  "mcpServers": {
    "phone": {
      "command": "/absolute/path/bin/agent-phone-mcp"
    }
  }
}
```

支持 Agent Skills 的客户端也可安装 [随附的电话 Skill](../plugin/skills/agent-phone-bridge/SKILL.md)。自研 Agent 可用任意标准 MCP SDK 连接同一个 stdio 服务，完成 `initialize` 后用 `tools/list` 读取参数表。

如果 Agent 跑在 Docker 或另一台机器上，stdio 命令会在 Agent 所在的环境执行。要使用 Mac 蓝牙，可在拨号 Mac 上安装模块，并通过已有的、使用密钥验证的 SSH 连接，让 Agent 在那台 Mac 上启动 MCP 命令。MCP 服务与拨号命令应在同一台机器读写队列，避免跨容器或网络同时打开 SQLite 文件。

## 从 Agent 验收

向自己的 Agent 输入：

> 帮我准备一次模拟电话，号码 +12025550123，目的为“确认现在是否方便通话”。把请求编号告诉我。

Agent 应调用 `phone_prepare`，再回报 `pending` 和请求编号。接着在拨号电脑运行以下命令，并输入 `CALL`：

```sh
"$HOME/.local/share/agent-phone-bridge/venv/bin/agent-phone" approve '<请求编号>' --backend simulator
```

再让 Agent 用同一个编号查结果，应得到 `state: finished` 和 `result: simulated`。准备后也可以让 Agent 撤销，撤销成功的请求无法审批。

| MCP 工具 | 输入 | 用途 |
| --- | --- | --- |
| `phone_prepare` | `request_id`、`destination`、`purpose` | 创建待审批任务，同一次提交重试时复用 UUID |
| `phone_status` | `request_id` | 读取该次通话的状态、结束原因及可用计时 |
| `phone_cancel` | `request_id` | 撤销尚未拨出的请求 |

回执描述呼叫状态，当前接口不返回对方的口头答复或录音。Agent 使用用户给出的号码，或使用宿主环境已授权的通讯录查找号码。

## 切换到真实电话

使用安卓手机 SIM 时，在支持的 Mac 上运行 `./scripts/install.sh mac`，继续完成[蓝牙配对和百炼设置](MAC_ANDROID.md)。审批时使用 `--backend mac-bluetooth`。已有 SIP 中继也可选 [LiveKit 后端](../README.md#livekit-sip-backend)。

API Key 仅配置在拨号终端，三个 MCP 工具无需凭据。单次请求审批流程保留在操作者侧。不同 Agent 可接入同一套 MCP 工具，但应只给可信的私人会话提供自己的电话队列。
