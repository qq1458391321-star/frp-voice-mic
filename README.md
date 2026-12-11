# FRP 无线麦：把手机当 Windows 电脑麦克风

> 通过 WebSocket + frp 把 Android / iPhone 手机麦克风送到 Windows，解码后写入
> VB-Audio Virtual Cable，微信、会议软件选择 `CABLE Output` 即可使用。

把手机麦克风通过 **frp 的一个 TCP 端口**送到 Windows 电脑，解码后灌入
**VB-Audio Virtual Cable**，微信 PC 端选择 `CABLE Output` 作为麦克风即可说话。

```
手机 App ──WebSocket/二进制音频──▶ frps:18765 ──TCP──▶ frpc ──▶ 127.0.0.1:18765
                                                                  │
                                                          PC 接收服务
                                                                  │
                                                          CABLE Input
                                                                  │
微信麦克风 ◀── CABLE Output ◀──────────────────────────────────────┘
```

## iOS 原生端（GitHub Actions 打包）

仓库已新增纯原生 SwiftUI 工程 `ios-app/`，最低支持 iOS 15，使用
`AVAudioEngine`、`AVAudioConverter` 和 `URLSessionWebSocketTask`，
无 SPM / CocoaPods 依赖。它和 Android 端、`pc-server` 使用完全相同的
WebSocket 鉴权、`hello/ping/pong/status` 文本帧、10 字节二进制帧头及
IMA-ADPCM 编码。

### 获取未签名 IPA

1. 推送包含 `ios-app/**` 的提交，或打开 GitHub **Actions** 手动运行
   **Build iOS unsigned IPA**。
2. 工作流会先在 iPhone 模拟器上运行单元测试，再编译关闭签名的真机 App。
3. 在运行记录底部下载 `FRPVoiceMic-unsigned-<分支或标签>.zip`，解压得到
   `FRPVoiceMic-unsigned.ipa`。
4. 推送 tag 时，如果同名 GitHub Release 已存在，工作流也会自动附加该 IPA。

### 用爱思助手签名安装

1. Windows 打开爱思助手并连接 iPhone。
2. 进入 **工具箱 → IPA 签名**（部分版本叫“应用签名”）。
3. 选择 `FRPVoiceMic-unsigned.ipa`，用个人 Apple ID 登录并签名。
4. 安装后按提示允许 **麦克风** 和 **本地网络**。
5. 若提示未受信任，到 `设置 → 通用 → VPN 与设备管理` 信任证书；
   iOS 16+ 如提示开发者模式，到 `设置 → 隐私与安全性 → 开发者模式` 开启并重启。

免费个人 Apple ID 的签名通常 7 天过期，到期需要重新签名。详细使用、
协议对齐和排障说明见 [ios-app/README.md](ios-app/README.md)。

## 1. 当前电脑端状态

- 已安装官方 **VB-CABLE Driver Pack 4.5**，安装包来自
  `https://download.vb-audio.com/Download_CABLE/VBCABLE_Driver_Pack45.zip`，
  数字签名验证通过（发布者 `BUREL VINCENT Entrepreneur individuel`）。
- 系统已出现：
  - 播放端 `CABLE Input (VB-Audio Virtual Cable)`
  - 录音端 `CABLE Output (VB-Audio Virtual Cable)`
- 本机安装后**无需重启**即可使用；如果个别机器看不到设备，重启一次再检查。
- Windows 声音设置里播放端可能显示为 `扬声器 (VB-Audio Virtual Cable)`，
  它对应的就是 waveOut 名称 `CABLE Input`；录音端一定认准 `CABLE Output`。
- PC 服务默认监听 `0.0.0.0:18765`，WebSocket 路径 `/ws`。

## 2. 目录

```
frp-voice-mic/
├─ README.md
├─ .github/workflows/
│  └─ build-ios-ipa.yml   测试并打包无签名 iOS IPA
├─ ios-app/
│  ├─ project.yml         XcodeGen 工程定义
│  ├─ FRPVoiceMic/        SwiftUI、音频采集、WebSocket、ADPCM
│  └─ FRPVoiceMicTests/   URL、帧协议、ADPCM 与状态解析测试
└─ pc-server/
   ├─ server.py          WebSocket 接收、鉴权、单连接接管
   ├─ audio_sink.py      winmm waveOut 输出、抖动缓冲、欠载补静音
   ├─ codec.py           PCM16LE / IMA-ADPCM 编解码与测试向量
   ├─ jitter_buffer.py   抗乱序、防堆积的音频缓冲
   ├─ config.py          config.json 首次生成与 Token
   ├─ frp_template.py    HUD 复制的 frpc.toml 模板
   ├─ frpc.toml.example  可直接改用的 frpc 单端口配置
   ├─ desktop_ui.py      桌面控制台、托盘菜单与窗口状态
   ├─ desktop_service.py 可启停/重启的接收服务控制器
   ├─ status_hud.py      兼容入口，实际调用 desktop_ui
   ├─ tray_icon.py       托盘图标与状态颜色
   ├─ service_control.py 公网隧道启动/暂停
   ├─ ui_state.py        悬浮条位置持久化
   ├─ test_client.py     本机回环推流与 CABLE Output 录音验证
   ├─ start.bat          双击启动托盘程序
   ├─ requirements.txt
   ├─ pytest.ini
   ├─ tests/
   └─ .venv/             Python 3.14 虚拟环境
```

## 3. 安装与启动

### 3.1 首次准备

```powershell
cd pc-server
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

开发与验证环境为 Python **3.14.4**，`websockets 17.4`、`pytest 9.2.0`、
`pystray 0.19.5`、`Pillow 13.0.0` 已安装。

### 3.2 启动

- 双击 `pc-server\start.bat`：无控制台窗口，托盘出现图标，悬浮条默认隐藏。
- 需要直接显示悬浮条（调试用）：

```powershell
cd pc-server
.\.venv\Scripts\python.exe status_hud.py --show-hud
```

- 正常启动（隐藏到托盘）：

```powershell
.\.venv\Scripts\python.exe status_hud.py
```

当前安卓安装包：`dist\frp-voice-mic-1.0.2.apk`。这一版把手机端主界面
压缩为单屏布局，缩小“开始传音”按钮并保留全部设置与状态信息，正常
手机无需下滑即可看全；小屏或超大系统字体下仍可滚动兜底。上一版
`1.0.1` 修复了 20ms 声卡周期误取 60ms 输入导致的语音截断，并把公网
积压丢帧阈值从 120ms 放宽到 400ms。

- 纯命令行模式（适合排障、无桌面环境）：

```powershell
.\.venv\Scripts\python.exe status_hud.py --headless
# 等价于
.\.venv\Scripts\python.exe server.py --headless
```

- 查看系统输出设备：

```powershell
.\.venv\Scripts\python.exe server.py --list-devices
```

### 3.3 首次生成的 `config.json`

首次启动会在 `pc-server\config.json` 自动生成：

```json
{
  "host": "0.0.0.0",
  "port": 18765,
  "token": "<首次启动自动生成的 8 位 Token>",
  "device_keyword": "CABLE Input",
  "output_sample_rate": 48000,
  "output_channels": 2,
  "gain": 1.0,
  "target_buffer_ms": 120,
  "max_buffer_ms": 400,
  "reorder_wait_ms": 0,
  "fallback_to_default": false
}
```

- Token 为 **8 位大写字母+数字**，不会包含 `0/O/1/I`。
- 手机端必须使用同一个 Token。
- `output_sample_rate` 默认 **48000**。这是实测结论：VB-CABLE 在 16 kHz
  输出时存在时钟漂移，积压会持续增长；48 kHz 输出可稳定在约 60–80 ms。
- `gain` 可在 HUD 运行时改配置文件后重启，或启动时加 `--gain 1.5`。
- 启动时会先枚举声卡，默认最多尝试 7 次、每次间隔 750 ms，给开机阶段的
  虚拟声卡留出就绪时间。`fallback_to_default=false` 时未命中目标不会改写到
  默认扬声器，而是保持 `sink_ok=false` 并显示错误。
- 如需调整等待时间，可增加 `device_retry_count`（重试次数）和
  `device_retry_interval_ms`（每次间隔毫秒）；不配置时使用上述默认值。

## 4. 托盘与控制面板

启动后默认只显示 Windows 托盘图标，控制面板不出现，也不会长期置顶遮挡
其他窗口。托盘图标在系统托盘的 `^` 溢出区里。

- 托盘图标颜色：绿=手机已连接，黄=等待连接，红=输出声卡不可用。
- 控制面板标题栏使用与托盘相同的麦克风图标，状态点颜色同步。
- 鼠标悬停显示当前状态和延迟。
- 右键菜单：
  - `打开控制面板`
  - `复制 Token`
  - `复制 frpc 配置`
  - `退出`
- 控制面板采用浅色背景、白色圆角卡片和两列信息布局。
- 面板显示实时音量、延迟、编码、`公网 WSS`/`局域网`、输出声卡名和最近日志。
- 输出声卡下拉框支持刷新和“应用并重启”，默认会匹配 `CABLE Input` 的完整设备名；
  未命中或异常回退时，托盘和面板会显示红色告警及目标/实际设备。
- 面板可按住标题栏拖动，位置保存到 `pc-server\ui_state.json`。
- 标题栏 `—` 和 `×` 只隐藏到托盘，服务继续运行。
- 标题栏 `□` 在 460×640 和工作区最大化之间切换；最大化后再点一次恢复。
- 打开控制面板时会激活一次并置于普通窗口最前；点击微信或其他窗口后
  它会被正常盖住，不会一直顶在最上面。
- 面板底部是独立的“停止服务/启动服务”和“退出”按钮：
  - 停止服务只停接收端和公网隧道，面板和托盘保留；按钮变为“启动服务”。
  - 退出会先确认，然后停止全部服务并关闭托盘。

停止服务会同时停止电脑端接收服务和公网隧道；如果配置了隧道守护脚本，
它会写入暂停标记，下次启动托盘程序时自动清除并恢复。

可选：如果同时使用自建服务面板，面板可以读取 `pc-server\status.json`
（每秒刷新）显示手机连接和延迟，并可启停服务、暂停/恢复公网隧道。状态文件
由 `server.py` 自动维护，不需要手工编辑。

如果托盘图标没有出现，先在托盘溢出区 `^` 里找；仍然没有就用
`--show-hud` 启动看报错，日志在 `pc-server\logs\pc-server.log`。

## 5. 微信 PC 麦克风设置

1. 启动 PC 服务，右键托盘图标打开控制面板，确认显示“等待手机连接”。
2. 微信 PC 端：`设置` → `音频`（不同版本叫“音视频通话”）。
3. 麦克风选择 **`CABLE Output (VB-Audio Virtual Cable)`**。
4. 手机连上并开始说话，HUD 音量条应跳动。
5. 微信语音输入/通话即可使用手机麦克风的声音。

注意：微信选择的是 **CABLE Output**（录音端），不是 `CABLE Input`。
PC 服务写入的是 **CABLE Input**（播放端）。

## 6. frp 单端口配置

### 6.1 PC 端 `frpc.toml`

把下面内容保存为 frpc 的配置文件（例如 `frpc.toml`，
也可以直接改 `pc-server\frpc.toml.example`），
替换 `serverAddr` 和 `auth.token`：

```toml
serverAddr = "你的frps公网IP"
serverPort = 7000
auth.method = "token"
auth.token = "你的frps_token"

[[proxies]]
name = "voice-mic"
type = "tcp"
localIP = "127.0.0.1"
localPort = 18765
remotePort = 18765
transport.useEncryption = true
transport.useCompression = false
```

说明：

- 只开 **一个 TCP 端口** `18765`，WebSocket 路径仍然是 `/ws`。
- `transport.useEncryption = true` 加密 frp 隧道；它不是 WSS。
- 音频已经是 ADPCM 压缩，关闭 frp 压缩可减少额外延迟。
- 如果 frps 的 `allowPorts` 限制端口，需要把 `18765` 加进去。
- 云服务器安全组/防火墙要放行 TCP `18765`。

### 6.2 frps 侧示例

```toml
bindPort = 7000
auth.method = "token"
auth.token = "你的frps_token"

allowPorts = [
  { start = 18765, end = 18765 }
]
```

### 6.3 手机连接地址

```text
ws://<frps公网IP>:18765/ws?token=<8位Token>
```

也可以把 Token 放在 HTTP Header（更推荐，避免被代理日志记录）：

```text
Authorization: Bearer <8位Token>
```

当前方案是明文 `ws://` + frp 传输加密，不是 `wss://`。如果以后要在公网
直接暴露 TLS，需要在 frps/nginx 侧再做 TLS 终止。

### 6.4 可选：HTTPS/WSS 反向代理入口

如果不想直接暴露 frp 端口，也可以用 nginx 做 TLS 终止，再通过 SSH 反向隧道
把公网请求转发到本机：

```text
手机 ──wss──▶ nginx 443 /voice-mic ──▶ 服务器 127.0.0.1:18888
                                              │ SSH 反向隧道
                                              ▼
                                    本机 127.0.0.1:18765
```

手机端服务器地址填：

```text
wss://你的域名/voice-mic
```

Token 仍是 `pc-server\config.json` 里的值，APP 会自动追加 `?token=...`。

nginx 只需要增加一个 WebSocket 反代 location：

```nginx
location = /voice-mic {
    proxy_pass http://127.0.0.1:18888/ws;
    proxy_http_version 1.1;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection "upgrade";
    proxy_set_header Authorization $http_authorization;
    proxy_read_timeout 3600s;
}
```

这里的 `/ws` 很重要：手机仍填写 `wss://域名/voice-mic`，nginx 会把
公共路径重写为接收端实际监听的 `/ws`，同时保留 `?token=...` 查询参数。

SSH 反向隧道示例：

```bash
ssh -N -R 127.0.0.1:18888:127.0.0.1:18765 user@你的服务器
```

排障：服务器执行 `ss -lntp | grep 18888` 应看到 `127.0.0.1:18888`；
本机执行 `Get-NetTCPConnection -LocalPort 18765 -State Listen` 应看到监听。
改完 nginx 必须先 `nginx -t` 再 `systemctl reload nginx`。

## 7. 通信协议

### 7.1 文本控制帧

手机 → 电脑：

```json
{"type":"hello","codec":"adpcm","sample_rate":16000,"channels":1,"frame_ms":20}
{"type":"ping","ts":1730000000000}
```

电脑 → 手机：

```json
{"type":"pong","ts":1730000000000,"server_rms":0.25,"buffer_ms":67,"ok":true,"sink":"CABLE Input (VB-Audio Virtual C","requested_device":"CABLE Input","actual_device":"CABLE Input (VB-Audio Virtual C","fallback":false}
{"type":"status","ok":true,"sink":"CABLE Input (VB-Audio Virtual C","sink_ok":true,"requested_device":"CABLE Input","actual_device":"CABLE Input (VB-Audio Virtual C","fallback":false,"codec":"adpcm"}
```

- `hello` 只接受 `codec=adpcm|pcm`、`sample_rate=16000`、`channels=1`、
  `frame_ms=20`；不匹配会以 `4002` 关闭。
- 未收到 `hello` 就发二进制音频会以 `4003` 关闭。
- 编码与 `hello` 不一致、坏帧会以 `4004` 关闭。
- 新连接会平滑接管旧连接，旧连接收到 `4000 replaced by new connection`。

### 7.2 二进制音频帧

10 字节小端帧头，格式 `<BBII`：

| 字段 | 类型 | 说明 |
|---|---|---|
| `magic` | uint8 | 固定 `0xA1` |
| `codec_id` | uint8 | `0x01` PCM16LE，`0x02` IMA-ADPCM |
| `seq` | uint32 LE | 单调递增帧序号 |
| `sample_count` | uint32 LE | 解码后采样点数，默认 320 |

PCM16LE payload 为 `sample_count * 2` 字节。

ADPCM payload：

- 4 字节块头 `<hBB`：`predictor`（int16 LE，第 0 个采样点原始值）、
  `step_index`（0..88）、`reserved`（0x00）。
- 后跟 `ceil((sample_count - 1) / 2)` 字节 nibble。
- 每字节**低 4 位在前，高 4 位在后**。
- 使用标准 IMA-ADPCM `INDEX_TABLE[16]` 与 `STEP_TABLE[89]`，公式见
  `pc-server\codec.py`。

参考测试向量（解码）：

```text
payload = e8 03 00 00 77 77   # predictor=1000, index=0, codes 7,7,7,7
sample_count = 5
输出 = [1000, 1011, 1041, 1104, 1240]
```

## 8. 自动化测试

```powershell
cd pc-server
.\.venv\Scripts\python.exe -m pytest
```

覆盖：

- ADPCM 固定向量、PCM 往返、正弦波精度、坏帧。
- 抖动缓冲乱序、重复/过期帧、缺号等待、超过 200 ms 自动丢弃。
- WebSocket Token 401、`hello/status`、`ping/pong`、单连接接管、
  `hello` 前禁止音频。

本机实测结果：`44 passed`。

iOS 工程另有 17 项 XCTest，覆盖 URL 拼接、Token 编码、帧头、
PCM16LE、ADPCM 固定向量与解码、服务端状态 JSON；GitHub Actions 会在
模拟器上先运行这些测试，再编译真机未签名 App。

### 8.1 真实回环

先启动服务：

```powershell
.\.venv\Scripts\python.exe server.py --headless
```

另开终端：

```powershell
.\.venv\Scripts\python.exe test_client.py --codec both --seconds 2 --capture
```

`--capture` 会同时录 `CABLE Output`，验证声音确实进入虚拟声卡。
本机实测：

```text
[adpcm] 100 帧 / 2.01s, RTT avg=3.1ms max=14.1ms
[adpcm] server_rms=0.2482 buffer_ms=67
[pcm]   100 帧 / 2.00s, RTT avg=2.4ms max=9.5ms
[pcm]   server_rms=0.2485 buffer_ms=80
[capture] RMS=0.1605，虚拟声卡回环有效
```

## 9. 常见排障

| 现象 | 处理 |
|---|---|
| 系统没有 `CABLE Input/Output` | 重启一次；设备管理器看 `VB-Audio Virtual Cable`；运行 `server.py --list-devices` |
| HUD 红灯“输出声卡未就绪” | 查看 `sink_error` 和可用设备；确认 VB-CABLE 已启用，并把 `device_keyword` 设为 `CABLE Input` |
| 手机连不上，HTTP 401 | Token 不一致；检查 `config.json` 和手机端 |
| 连接后立即 4002 | `hello` 的采样率/声道/帧长不对，必须是 16k/1ch/20ms |
| 连接后立即 4003 | 先发 `hello`，再发二进制音频 |
| 连接后立即 4004 | 帧头 magic/长度/编码不对，或 `hello` 与实际编码不一致 |
| 旧手机连接被踢，代码 4000 | 正常：新连接接管旧连接，防止断网重连卡住 |
| 延迟越来越大 | 确认 `output_sample_rate=48000`；检查网络；`max_buffer_ms=400` 会自动丢弃旧帧 |
| 微信里没声音 | 微信麦克风必须选 `CABLE Output`；HUD 音量条是否跳动；系统麦克风隐私权限 |
| 声音太小/爆音 | 调 `gain`（0.5–2.0）；手机端降低输入增益；避免超过 1.0 太多 |
| 公网连不上 | frps `allowPorts`、云安全组、Windows 防火墙、`remotePort` 是否放行 |
| 托盘图标找不到 | 点任务栏右下角 `^` 展开溢出区；仍没有则用 `status_hud.py --show-hud` 看异常 |
| 悬浮条不出现 | 右键托盘图标选择“打开控制面板”；位置保存在 `ui_state.json` |
| 停止服务后公网不可用 | 这是预期行为；重新启动 `start.bat` 会清除 `paused.flag` 并恢复隧道 |
| 出现两份公网隧道 | `tunnel.ps1` 已有互斥锁，正常只会保留一份；检查 `paused.flag` 和进程 |

## 10. 安全与限制

- Token 是唯一鉴权，8 位随机；泄露后直接改 `config.json` 的 `token` 并重启。
- URL query Token 可能被反向代理/日志记录；手机端优先用
  `Authorization: Bearer`。
- 当前只允许 **1 个活跃推流连接**；新连接会接管旧连接。
- 当前只支持 **16 kHz / 单声道 / 20 ms** 输入；PC 输出默认 48 kHz 立体声。
- PC 接收端仅支持 Windows；输出后端使用 `winmm.dll`，不依赖任何 C 扩展，
  Python 3.14 可直接运行。iOS 端只负责采集、编码和推送，不包含 PC 输出。

## 11. 后续优化记录

本次修复、实测数据和待优化项见
[OPTIMIZATION_NOTES.md](OPTIMIZATION_NOTES.md)。

## 12. 许可证

本项目基于 [MIT License](LICENSE) 开源。
