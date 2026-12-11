import SwiftUI
import UIKit

struct ContentView: View {
    @ObservedObject var controller: MicStreamController

    @AppStorage("ios.server") private var server = ""
    @AppStorage("ios.port") private var portText = "18765"
    @AppStorage("ios.secure") private var secure = false
    @AppStorage("ios.token") private var token = ""
    @AppStorage("ios.codec") private var codecRawValue = AudioCodec.adpcm.rawValue

    var body: some View {
        ScrollView {
            VStack(spacing: 16) {
                header
                connectionCard
                levelCard
                statusCard
                diagnosticsCard
                footerHint
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 20)
            .frame(maxWidth: .infinity)
        }
        .background(Color(uiColor: .systemGroupedBackground).ignoresSafeArea())
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 10) {
                Image(systemName: "mic.fill")
                    .font(.system(size: 26, weight: .semibold))
                    .foregroundStyle(.white)
                    .frame(width: 48, height: 48)
                    .background(
                        LinearGradient(
                            colors: [.teal, .blue],
                            startPoint: .topLeading,
                            endPoint: .bottomTrailing
                        )
                    )
                    .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))

                VStack(alignment: .leading, spacing: 2) {
                    Text("FRP 无线麦")
                        .font(.title2.weight(.bold))
                    Text("iPhone 麦克风 → Windows 虚拟声卡")
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                }
            }
            Text("与 Android 端、pc-server 使用同一套 WebSocket 与音频帧协议。")
                .font(.footnote)
                .foregroundStyle(.secondary)
                .padding(.top, 2)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private var connectionCard: some View {
        VStack(alignment: .leading, spacing: 14) {
            cardTitle("服务器", systemImage: "network")

            HStack(alignment: .top, spacing: 10) {
                VStack(alignment: .leading, spacing: 6) {
                    Text("地址")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    TextField("192.168.1.104", text: $server)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled(true)
                        .keyboardType(.URL)
                        .textFieldStyle(.roundedBorder)
                }

                VStack(alignment: .leading, spacing: 6) {
                    Text("端口")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    TextField("18765", text: $portText)
                        .keyboardType(.numberPad)
                        .textFieldStyle(.roundedBorder)
                        .frame(width: 88)
                }
            }
            .disabled(controller.isActive)
            .opacity(controller.isActive ? 0.68 : 1)

            Text("可填 IP、域名、`域名/voice-mic`，也可粘贴完整 ws/wss 地址；此时端口框不生效。")
                .font(.caption2)
                .foregroundStyle(.secondary)

            VStack(alignment: .leading, spacing: 6) {
                Text("Token")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                SecureField("pc-server/config.json 中的 Token", text: $token)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled(true)
                    .textFieldStyle(.roundedBorder)
            }
            .disabled(controller.isActive)
            .opacity(controller.isActive ? 0.68 : 1)

            VStack(alignment: .leading, spacing: 8) {
                Text("协议")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                Picker("协议", selection: $secure) {
                    Text("ws（局域网 / frp）").tag(false)
                    Text("wss（TLS 反代）").tag(true)
                }
                .pickerStyle(.segmented)
            }
            .disabled(controller.isActive)
            .opacity(controller.isActive ? 0.68 : 1)

            VStack(alignment: .leading, spacing: 8) {
                Text("音频编码")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                Picker("音频编码", selection: $codecRawValue) {
                    ForEach(AudioCodec.allCases) { codec in
                        Text(codec.displayName).tag(codec.rawValue)
                    }
                }
                .pickerStyle(.segmented)
            }
            .disabled(controller.isActive)
            .opacity(controller.isActive ? 0.68 : 1)

            HStack(spacing: 10) {
                Button {
                    if controller.isActive {
                        controller.stop()
                    } else {
                        controller.start(settings: makeSettings())
                    }
                } label: {
                    HStack(spacing: 8) {
                        Image(systemName: controller.isActive ? "stop.fill" : "waveform")
                        Text(controller.isActive ? "停止传音" : "开始传音")
                            .fontWeight(.semibold)
                    }
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 12)
                }
                .buttonStyle(
                    ActionButtonStyle(
                        color: controller.isActive ? .red : .blue
                    )
                )

                if controller.isActive {
                    Button {
                        controller.toggleMute()
                    } label: {
                        Image(systemName: controller.isMuted ? "mic.slash.fill" : "mic.fill")
                            .font(.system(size: 18, weight: .semibold))
                            .frame(width: 48, height: 44)
                    }
                    .buttonStyle(
                        ActionButtonStyle(
                            color: controller.isMuted ? .orange : .teal
                        )
                    )
                    .accessibilityLabel(controller.isMuted ? "取消静音" : "静音")
                }
            }
            .padding(.top, 2)

            if controller.needsSystemSettings {
                Button("打开系统设置，允许麦克风") {
                    guard let url = URL(string: UIApplication.openSettingsURLString) else {
                        return
                    }
                    UIApplication.shared.open(url)
                }
                .font(.footnote.weight(.semibold))
            }
        }
        .cardStyle()
    }

    private var levelCard: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                cardTitle("输入音量", systemImage: "waveform")
                Spacer()
                Text(controller.isMuted ? "已静音" : levelLabel)
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(controller.isMuted ? .orange : .secondary)
            }

            GeometryReader { geometry in
                ZStack(alignment: .leading) {
                    Capsule()
                        .fill(Color(uiColor: .tertiarySystemFill))
                    Capsule()
                        .fill(
                            LinearGradient(
                                colors: [.green, .yellow, .orange, .red],
                                startPoint: .leading,
                                endPoint: .trailing
                            )
                        )
                        .frame(
                            width: max(
                                0,
                                geometry.size.width * CGFloat(controller.inputLevel)
                            )
                        )
                        .animation(.linear(duration: 0.06), value: controller.inputLevel)
                }
            }
            .frame(height: 14)
            .clipShape(Capsule())

            Text("音频固定转换为 16 kHz / 单声道 / Int16 PCM，随后按 320 样本（20 ms）分帧。")
                .font(.caption2)
                .foregroundStyle(.secondary)
        }
        .cardStyle()
    }

    private var statusCard: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 8) {
                Circle()
                    .fill(statusColor)
                    .frame(width: 10, height: 10)
                Text(controller.statusTitle)
                    .font(.headline)
                Spacer()
                Text("\(controller.rttMilliseconds.map { String($0) } ?? "--") ms")
                    .font(.system(.caption, design: .monospaced))
                    .foregroundStyle(.secondary)
            }

            Text(controller.statusDetail)
                .font(.subheadline)
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)

            if let warning = controller.audioWarning {
                Label(warning, systemImage: "exclamationmark.triangle.fill")
                    .font(.caption)
                    .foregroundStyle(.orange)
            }

            Divider()

            detailRow("服务端声卡", controller.sinkDescription)
            if !controller.actualDevice.isEmpty {
                detailRow("实际设备", controller.actualDevice)
            }
            if !controller.requestedDevice.isEmpty {
                detailRow("目标设备", controller.requestedDevice)
            }
            detailRow(
                "服务端缓冲",
                controller.serverBufferMilliseconds.map { "\($0) ms" } ?? "--"
            )
            detailRow(
                "编码",
                controller.serverCodec.isEmpty
                    ? selectedCodec.displayName
                    : controller.serverCodec.uppercased()
            )
            detailRow(
                "已发送 / 丢弃",
                "\(controller.sentFrames) / \(controller.droppedFrames) 帧"
            )

            if controller.fallback {
                Label(
                    "服务端已回退到其他声卡，请检查 VB-CABLE 是否可用。",
                    systemImage: "arrow.triangle.2.circlepath"
                )
                .font(.caption.weight(.semibold))
                .foregroundStyle(.orange)
            }

            if !controller.sinkError.isEmpty {
                Text("sink_error：\(controller.sinkError)")
                    .font(.caption)
                    .foregroundStyle(.red)
                    .textSelection(.enabled)
            }

            Text(controller.maskedURL)
                .font(.system(.caption2, design: .monospaced))
                .foregroundStyle(.secondary)
                .lineLimit(2)
                .textSelection(.enabled)
        }
        .cardStyle()
    }

    private var diagnosticsCard: some View {
        VStack(alignment: .leading, spacing: 10) {
            cardTitle("诊断信息", systemImage: "stethoscope")
            if controller.diagnostics.isEmpty {
                Text("开始连接后，这里会显示握手、服务端确认和重连记录。")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            } else {
                ForEach(Array(controller.diagnostics.prefix(6).enumerated()), id: \.offset) { item in
                    Text(item.element)
                        .font(.system(.caption2, design: .monospaced))
                        .foregroundStyle(.secondary)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .textSelection(.enabled)
                }
            }
        }
        .cardStyle()
    }

    private var footerHint: some View {
        VStack(alignment: .leading, spacing: 6) {
            Label("已启用后台 audio 模式，锁屏后仍保持采集与推流。", systemImage: "iphone")
            Label("只有服务端 status/pong 返回 sink_ok=true 才会显示“正在传音”。", systemImage: "checkmark.shield")
            Label("Windows 端请确认 CABLE Input 已启用，微信麦克风选择 CABLE Output。", systemImage: "speaker.wave.2")
        }
        .font(.caption2)
        .foregroundStyle(.secondary)
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, 4)
    }

    private var selectedCodec: AudioCodec {
        AudioCodec(rawValue: codecRawValue) ?? .adpcm
    }

    private var levelLabel: String {
        if controller.inputLevel <= 0.001 {
            return "静音"
        }
        return "\(Int(min(1, controller.inputLevel * 100)))%"
    }

    private var statusColor: Color {
        if controller.isActive, controller.audioWarning != nil {
            return .orange
        }
        switch controller.phase {
        case .idle:
            return .gray
        case .connecting, .handshaking, .reconnecting:
            return .orange
        case .streaming:
            return controller.fallback ? .orange : .green
        case .degraded, .error:
            return .red
        }
    }

    private func makeSettings() -> StreamSettings {
        StreamSettings(
            server: server,
            port: Int(portText.trimmingCharacters(in: .whitespacesAndNewlines)) ?? 0,
            secure: secure,
            token: token,
            codec: selectedCodec
        )
    }

    private func cardTitle(_ title: String, systemImage: String) -> some View {
        Label(title, systemImage: systemImage)
            .font(.subheadline.weight(.semibold))
            .foregroundStyle(.primary)
    }

    private func detailRow(_ title: String, _ value: String) -> some View {
        HStack(alignment: .top, spacing: 8) {
            Text(title)
                .font(.caption)
                .foregroundStyle(.secondary)
                .frame(width: 78, alignment: .leading)
            Text(value)
                .font(.caption)
                .frame(maxWidth: .infinity, alignment: .leading)
                .textSelection(.enabled)
        }
    }
}

private struct ActionButtonStyle: ButtonStyle {
    let color: Color

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .foregroundStyle(.white)
            .background(color.opacity(configuration.isPressed ? 0.72 : 1))
            .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
            .scaleEffect(configuration.isPressed ? 0.985 : 1)
    }
}

private struct CardStyle: ViewModifier {
    func body(content: Content) -> some View {
        content
            .padding(16)
            .background(
                RoundedRectangle(cornerRadius: 18, style: .continuous)
                    .fill(Color(uiColor: .secondarySystemGroupedBackground))
            )
            .overlay(
                RoundedRectangle(cornerRadius: 18, style: .continuous)
                    .stroke(Color.primary.opacity(0.06), lineWidth: 1)
            )
    }
}

private extension View {
    func cardStyle() -> some View {
        modifier(CardStyle())
    }
}
