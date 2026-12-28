# 安卓 SIM 外呼与 Mac 蓝牙安装

用配对安卓手机自己的 SIM 拨出电话。Mac 的内置蓝牙传输通话音频，百炼识别来话、生成答复并合成语音。这条路径只需要百炼的凭据。没有 LiveKit、SIP 中继或本地大模型安装步骤。

## 1. 安装

准备一台有可用语音 SIM 的安卓手机，以及一台能使用 [AI Caller 内置蓝牙方案](https://github.com/lzsnolimit/ai-caller/tree/312e6dad79655f6e538c914c399475a2cdec4555/server/mac/native) 的 Mac。蓝牙控制器的兼容性用第 2 步实测。建议先接好有线键鼠或使用自带键盘和触控板。通话和配对期间 Mac 会临时释放系统蓝牙控制器，正常退出后自动恢复。

安装 [Homebrew](https://brew.sh/)，再在 Mac 终端运行：

```sh
xcode-select --install
brew install python@3.11 blueutil
git clone https://github.com/lingyue328/agent-phone-bridge.git
cd agent-phone-bridge
PHONE_BRIDGE_PYTHON="$(brew --prefix python@3.11)/bin/python3.11" ./scripts/install.sh mac
. "${XDG_DATA_HOME:-$HOME/.local/share}/agent-phone-bridge/venv/bin/activate"
agent-phone setup-mac
```

等命令行工具安装结束后再执行后续命令。如果 macOS 提示蓝牙权限，在「系统设置 → 隐私与安全性 → 蓝牙」允许当前终端。安装器会在本机下载并编译固定版本的 AI Caller 蓝牙运行时。它作为独立依赖使用，许可证见 [AI Caller LICENSE](https://github.com/lzsnolimit/ai-caller/blob/312e6dad79655f6e538c914c399475a2cdec4555/LICENSE)。

## 2. 配对安卓手机

1. 开启 Mac 蓝牙，断开系统蓝牙耳机等正在连接的配件，退出占用原生蓝牙控制器的其他网关。
2. 在安卓「设置 → 关于手机 → 状态信息」找**蓝牙地址**。不同品牌位置不同，也可在设置内搜索「蓝牙地址」。开启手机蓝牙并停留在可被发现的蓝牙设置页面。
3. 在项目目录创建权限为 600 的私有配置文件，打开它，填上自己的 `PHONE_BRIDGE_ANDROID_ADDRESS`。

```sh
cp -n .env.example .env
chmod 600 .env
open -e .env
```

```sh
set -a
. ./.env
set +a
agent-phone pair-mac
```

电脑终端出现数字提示时，和手机弹窗逐位核对。两边一致，才在手机确认并在终端输入同样的数字。配对资料会自动存在 Mac 的私有数据目录。专用配对可能替换安卓手机原先与这台 Mac 的系统配对。配对成功后再执行：

```sh
agent-phone check-mac
```

结果 `android_hfp: authenticated_idle` 表示已建立加密免提控制连接，并查到手机当前没有通话。同一回执里的 `wideband_negotiation: true` 表示双方支持宽带协商，实际音频编码会在通话接通后确定。这一步不会拨号。失败时先确认手机在附近、已配对且没有通话，Mac 系统蓝牙已开启。若中断后系统蓝牙没自动恢复，可以在系统设置重新打开。

## 3. 填百炼 API Key

在[阿里云百炼](https://bailian.console.aliyun.com/)切到**华北 2（北京）**，在目标业务空间创建 API Key。复制 Key 及同一个业务空间的 `ws-` 开头 ID。若创建 Key 时选择了部分模型授权，允许 `qwen-audio-3.1-asr-flash-streaming`、`qwen-plus` 和 `qwen3-tts-flash-realtime`。各模型的额度和计费在百炼控制台分别查看。[官方 Key 配置说明](https://help.aliyun.com/zh/model-studio/get-api-key/)

在刚才的 `.env` 里填上 `DASHSCOPE_API_KEY` 和 `DASHSCOPE_WORKSPACE_ID`，等号后分别填自己的完整 Key 和空间 ID。保留此前的蓝牙地址，用同样的命令加载：

```sh
set -a
. ./.env
set +a
agent-phone check-bailian
```

显示 `bailian: speech_sockets_ready` 表示识别和合成的 WebSocket 均已连接，合成会话通过配置检查。检查不提交音频或文字，识别和对话的模型权限及免费额度仍以百炼控制台为准。密钥只给拨号终端，别贴进 MCP 配置、聊天、截图或 Git。

## 4. 拨第一通

先用自己的另一部手机或知情的测试对象。执行前替换目标号码，格式为 `+国家码和完整号码`。

```sh
request_id="$(uuidgen)"
agent-phone prepare "$request_id" '<带国家码的号码>' '问一下对方现在是否方便通话'
agent-phone approve "$request_id" --backend mac-bluetooth
agent-phone status "$request_id"
```

也可以让管家通过现有 MCP 的 `phone_prepare` 准备任务，再在终端用同一个编号审批。审核显示的号码和目的后输入 `CALL`。默认接通后最长 60 秒，等待对方回答的静默窗口是 10 秒。在 `.env` 中可调整 `PHONE_BRIDGE_MAX_SECONDS`、`PHONE_BRIDGE_IDLE_SECONDS`。接通后留出拿起手机的时间，再按较慢的语速说首句。先验收首句、双向语音和挂断。蓝牙优先协商 mSBC 16 kHz 宽带，不支持宽带时使用 CVSD 8 kHz。终端会显示每通电话实际使用的编码和采样率。百炼输出 24 kHz，运营商线路也会影响最终听感。

手机的默认语音 SIM 决定拨出线路，双卡手机建议先设定默认语音 SIM，避免拨号时要求手动选卡。来话音频、任务和对话文本会发送给百炼处理，使用前请取得必要同意。模块不保存录音或转录文本。实际拨号及云模型调用可能分别产生费用。回执解释的是通话结束状态。若回执停在 `running`，请在手机确认电话已结束后运行 `agent-phone resolve <请求编号>`，程序不会自动重拨。

## 通话默认值

Mac 后端使用已调优的普通话音频处理。合成输出为 24 kHz，确认接听后通常等约 620 毫秒再开场，并至少监听 220 毫秒的蓝牙音频。首句只在需要时延长有声部分，保留音高和自然停顿。滤波、音量平衡、持续嘶声抑制和回声抵消使用相同的默认逻辑。正常话尾以约 380 毫秒停顿判断，一般静默等待 10 秒，接通后的通话上限默认 60 秒。

独立安装版使用百炼做识别和对话。它的回答内容和响应时间会随云模型及网络变化。调整通话默认值前，应使用同一组音频验证开场、正常对话、弱声、杂音以及挂断指令。
