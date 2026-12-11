# FRP 无线麦 iOS 原生端

SwiftUI 原生 App，最低支持 **iOS 15.0**。它把 iPhone 麦克风转换为
`16 kHz / 单声道 / Int16 PCM`，按 **20 ms（320 样本）** 分帧，通过
`URLSessionWebSocketTask` 发送给现有 `pc-server`。

工程不依赖 SPM 或 CocoaPods，音频、WebSocket、ADPCM 编解码均为系统 API / 本地 Swift 实现。

## 1. 与现有端兼容

- WebSocket 路径、Token `Authorization: Bearer` 与 URL `?token=` 同时兼容。
- 文本帧：`hello`、`ping`、`pong`、`status`、`bye`。
- 二进制帧头：10 字节小端 `<BBII>`，magic `0xA1`。
- PCM：`codec_id=0x01`，320 样本，640 字节小端 PCM16。
- IMA-ADPCM：`codec_id=0x02`，4 字节块头
  `predictor:int16 LE | step_index:u8 | reserved:u8`，
  后跟 160 字节 nibble；低 4 位在前、高 4 位在后。
- ADPCM 编码器与 `android-app/.../ImaAdpcmCodec.kt`、
  `pc-server/codec.py` 保持一致，并对固定 320 样本向量逐字节断言。

只有收到服务端 `status` 或 `pong`，并且 `sink_ok=true` 时，界面才显示
**“正在传音”**。若 `sink_ok=false`，显示 **“服务端声卡异常”**；
若 `fallback=true`，显示 **“正在传音（已回退）”** 及实际设备。

## 2. 目录

```text
ios-app/
├─ project.yml                         XcodeGen 工程定义
├─ README.md
├─ FRPVoiceMic/
│  ├─ FRPVoiceMicApp.swift              App 入口
│  ├─ ContentView.swift                 中文 SwiftUI 界面
│  ├─ MicStreamController.swift         WebSocket、重连、心跳、状态机
│  ├─ AudioCaptureManager.swift         AVAudioEngine + AVAudioConverter
│  ├─ FrameProtocol.swift               帧头与 PCM16LE 封包
│  ├─ ImaAdpcmCodec.swift               IMA-ADPCM 编码/测试解码
│  ├─ WsUrlBuilder.swift                ws/wss 地址拼接与 Token 编码
│  ├─ ServerEvent.swift                 status/pong JSON 解析
│  ├─ Info.plist                        权限、后台 audio、ATS、局域网说明
│  └─ Assets.xcassets/                  App 图标
└─ FRPVoiceMicTests/
   ├─ FrameProtocolTests.swift
   ├─ WsUrlBuilderTests.swift
   ├─ ServerEventParserTests.swift
   └─ ImaAdpcmCodecTests.swift
```

## 3. 本地生成与测试

需要 macOS + Xcode 15 或更高版本：

```bash
cd ios-app
brew install xcodegen
xcodegen generate --spec project.yml
open FRPVoiceMic.xcodeproj
```

命令行测试：

```bash
xcodebuild test \
  -project FRPVoiceMic.xcodeproj \
  -scheme FRPVoiceMic \
  -destination 'platform=iOS Simulator,name=iPhone 16'
```

如果本机模拟器型号不同，把 `iPhone 16` 改成 Xcode 中实际存在的型号。

## 4. GitHub Actions 云打包

工作流文件：`.github/workflows/build-ios-ipa.yml`

触发方式：

- 手动：GitHub 仓库 → **Actions** → **Build iOS unsigned IPA** →
  **Run workflow**。
- 自动：修改 `ios-app/**` 或该工作流文件并 push。
- Tag：推送 tag 后仍会生成 Artifact；若同名 GitHub Release 已存在，
  会自动把未签名 IPA 上传到该 Release。

流水线执行：

1. 安装 XcodeGen 并生成 `.xcodeproj`。
2. 自动选择一个可用的 iPhone 模拟器，运行 `xcodebuild test`。
3. 以 `iphoneos / Release` 编译真机 `.app`，关闭代码签名。
4. 删除残留 `_CodeSignature` 与 `embedded.mobileprovision`。
5. 打包为标准结构：

```text
Payload/
└─ FRPVoiceMic.app/
```

6. 生成并上传：

```text
FRPVoiceMic-unsigned.ipa
```

Artifact 名称形如 `FRPVoiceMic-unsigned-main` 或
`FRPVoiceMic-unsigned-v1.0.0`，默认保留 14 天。

## 5. 爱思助手签名安装

CI 产出的是 **未签名 IPA**，不能直接安装，需要用你自己的 Apple ID 签名。

1. 在 Actions 运行记录底部下载 Artifact，并解压得到
   `FRPVoiceMic-unsigned.ipa`。
2. Windows 打开爱思助手，连接 iPhone，确认设备已正常识别。
3. 进入 **工具箱 → IPA 签名**（不同版本也可能叫“应用签名”）。
4. 选择 `FRPVoiceMic-unsigned.ipa`，使用个人 Apple ID 登录并开始签名。
5. 签名完成后，通过爱思助手安装到手机。
6. 首次启动按提示允许 **麦克风** 和 **本地网络**。
7. 若系统提示未受信任：`设置 → 通用 → VPN 与设备管理`，信任对应开发者证书。
8. iOS 16 及以上若出现开发者模式提示：
   `设置 → 隐私与安全性 → 开发者模式`，开启后重启手机。

注意：

- 免费个人 Apple ID 的签名通常 **7 天过期**，到期需要重新签名。
- 每次更换 Bundle ID、证书或描述文件后，应重新安装。
- 爱思助手版本界面可能略有差异，以“IPA/应用签名”入口为准。
- 不要把 Apple ID 密码、验证码或二次验证信息提交到仓库。

## 6. App 使用方法

### 局域网直连

```text
地址：192.168.1.104
端口：18765
协议：ws
Token：从 `pc-server/config.json` 复制的 8 位 Token
编码：IMA-ADPCM（推荐）
```

服务器地址也可以直接填完整：

```text
ws://192.168.1.104:18765/ws
```

### 公网 frp TCP 直连

```text
地址：<frps 公网 IP>
端口：18765
协议：ws
```

### WSS / nginx 反向代理

```text
地址：wss://你的域名/voice-mic
协议：wss
```

填完整 URL 时，App 会使用 URL 中已有的协议和端口，并保留路径
`/voice-mic`；端口输入框可留默认值。

如果使用 nginx 反向代理，`location = /voice-mic` 的上游应写成
`proxy_pass http://127.0.0.1:18888/ws;`，把公共路径 `/voice-mic`
重写为 `pc-server` 实际监听的 `/ws`。

### 状态判断

- **等待服务端确认**：WebSocket 已连接，但尚未收到声卡状态。
- **正在传音**：`sink_ok=true`。
- **正在传音（已回退）**：服务端回退到了其他输出设备。
- **服务端声卡异常**：`sink_ok=false`，音频不会进入电脑。
- **断线重连中**：1/2/4/8 秒指数退避，采集不停止。

静音按钮不会断开连接，而是继续发送等长静音帧，避免服务端因停流进入欠载。

## 7. 后台与权限

`Info.plist` 已配置：

- `NSMicrophoneUsageDescription`
- `NSLocalNetworkUsageDescription`
- `UIBackgroundModes = audio`
- `NSAppTransportSecurity.NSAllowsArbitraryLoads = true`
- `NSAppTransportSecurity.NSAllowsLocalNetworking = true`

保持后台录音的前提是 App 正在推流且未被用户从多任务界面强制结束。
iOS 仍可能因低电量模式、系统资源压力或权限撤销而中断；重新打开 App 后可再次开始。

## 8. 安全说明

- `ws://` 是明文 WebSocket，适合局域网和 frp 传输加密隧道；公网直连建议使用 WSS。
- Token 同时放在 URL query 与 `Authorization: Bearer` 中；URL query 可能被代理日志记录。
- 服务端同一时间只保留一个活跃手机连接；新连接会接管旧连接。
- 当前 App 不包含 SSL Pinning、证书管理或后台常驻服务，保持与现有协议最小兼容。
