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

安装 `pip install '.[sip]'`。配置自有的 LiveKit 外呼中继和模型服务，再用 `agent-phone approve <请求编号> --backend livekit` 拨出。配置项见 [.env.example](.env.example)。接通后先听，首句以较慢的语速播放。身份或来意有疑问时先澄清，任务问完时给对方补充的机会，明确拒绝时及时收尾。默认支持中文和英文、插话、静默结束及每通 60 秒的时长上限。

本版本的真实外呼适配器走 SIP。手机 SIM 的蓝牙免提接入需要另写适配器，可复用现有 MCP 工具和审批流程。SIP 适配器通过模拟服务端和实际 SDK 的联调，真实运营商的双向音质需要使用你自己的线路验收。
