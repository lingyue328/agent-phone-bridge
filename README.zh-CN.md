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

有安卓手机和 Mac，走 **安卓 SIM＋Mac 蓝牙＋阿里云百炼**。安装、配对、填 Key 和拨第一通电话见[完整步骤](docs/MAC_ANDROID.md)。不需要配置 LiveKit。

如果已有 SIP 外呼中继，也可以选择 [LiveKit SIP](README.md#livekit-sip-backend)。两个后端共用模拟和审核流程。
