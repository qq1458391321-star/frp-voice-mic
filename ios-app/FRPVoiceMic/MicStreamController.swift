import AVFoundation
import Combine
import Foundation

struct StreamSettings {
    let server: String
    let port: Int
    let secure: Bool
    let token: String
    let codec: AudioCodec
}

enum ConnectionPhase: Equatable {
    case idle
    case connecting
    case handshaking
    case streaming
    case degraded
    case reconnecting
    case error
}

final class MicStreamController: NSObject, ObservableObject {
    @Published private(set) var phase: ConnectionPhase = .idle
    @Published private(set) var isActive = false
    @Published private(set) var inputLevel: Float = 0
    @Published private(set) var rttMilliseconds: Int?
    @Published private(set) var serverBufferMilliseconds: Int?
    @Published private(set) var sentFrames: UInt32 = 0
    @Published private(set) var droppedFrames: UInt32 = 0
    @Published private(set) var sink: String = ""
    @Published private(set) var requestedDevice: String = ""
    @Published private(set) var actualDevice: String = ""
    @Published private(set) var fallback = false
    @Published private(set) var sinkOK: Bool?
    @Published private(set) var sinkError: String = ""
    @Published private(set) var serverCodec: String = ""
    @Published private(set) var statusDetail = "填写服务器与 Token 后开始传音。"
    @Published private(set) var audioWarning: String?
    @Published private(set) var diagnostics: [String] = []
    @Published private(set) var needsSystemSettings = false
    @Published var isMuted = false {
        didSet {
            muteLock.lock()
            mutedForEncoding = isMuted
            muteLock.unlock()
        }
    }

    private let audioCapture = AudioCaptureManager()
    private let encodeQueue = DispatchQueue(
        label: "com.frpvoicemic.ios.encode",
        qos: .userInteractive
    )
    private let delegateQueue: OperationQueue = {
        let queue = OperationQueue()
        queue.name = "com.frpvoicemic.ios.websocket"
        queue.maxConcurrentOperationCount = 1
        queue.qualityOfService = .userInitiated
        return queue
    }()
    private let configLock = NSLock()
    private let muteLock = NSLock()

    private var settings: StreamSettings?
    private var websocketURL: URL?
    private var socketSession: URLSession?
    private var webSocket: URLSessionWebSocketTask?
    private var socketOpened = false
    private var helloEnqueued = false
    private var serverConfirmed = false
    private var pendingSends = 0
    private var reconnectAttempt = 0
    private var reconnectScheduled = false
    private var reconnectToken = 0
    private var userStopped = true
    private var heartbeatTimer: Timer?
    private var lastReceivedAt = Date()
    private var firstStatusLogged = false
    private var activeCodec: AudioCodec = .adpcm
    private var encodeSequence: UInt32 = 0
    private var mutedForEncoding = false

    override init() {
        super.init()
        audioCapture.onFrame = { [weak self] samples, rms in
            self?.handleCapturedSamples(samples, rms: rms)
        }
        audioCapture.onError = { [weak self] message in
            self?.handleAudioError(message)
        }
    }

    deinit {
        heartbeatTimer?.invalidate()
        webSocket?.cancel(with: .goingAway, reason: nil)
        socketSession?.invalidateAndCancel()
        audioCapture.stop()
    }

    var statusTitle: String {
        if isActive, audioWarning != nil,
           phase == .streaming || phase == .degraded {
            return "音频采集异常"
        }
        switch phase {
        case .idle:
            return "未连接"
        case .connecting:
            return "正在连接"
        case .handshaking:
            return "等待服务端确认"
        case .streaming:
            return fallback ? "正在传音（已回退）" : "正在传音"
        case .degraded:
            return "服务端声卡异常"
        case .reconnecting:
            return "断线重连中"
        case .error:
            return "连接失败"
        }
    }

    var sinkDescription: String {
        guard let sinkOK else {
            return "尚未收到服务端声卡状态"
        }
        if sinkOK {
            if fallback, !actualDevice.isEmpty {
                return "已回退到：\(actualDevice)"
            }
            return sink.isEmpty ? "服务端声卡正常" : sink
        }
        if !sinkError.isEmpty {
            return "声卡不可用：\(sinkError)"
        }
        return sink.isEmpty ? "服务端声卡不可用" : "声卡不可用：\(sink)"
    }

    var maskedURL: String {
        guard let websocketURL else {
            return "--"
        }
        return WsUrlBuilder.maskedString(for: websocketURL)
    }

    func start(settings: StreamSettings) {
        guard !isActive else {
            return
        }

        let token = settings.token.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !settings.server.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            showValidationError("请先填写服务器地址")
            return
        }
        guard !token.isEmpty else {
            showValidationError("请先填写 Token")
            return
        }
        guard (1...65_535).contains(settings.port) else {
            showValidationError("端口必须在 1–65535 之间")
            return
        }
        guard let url = WsUrlBuilder.build(
            server: settings.server,
            port: settings.port,
            secure: settings.secure,
            token: token
        ) else {
            showValidationError("服务器地址无效，请填写 IP、域名或完整 ws/wss 地址")
            return
        }

        self.settings = settings
        websocketURL = url
        userStopped = false
        isActive = true
        needsSystemSettings = false
        phase = .connecting
        statusDetail = "正在请求麦克风权限…"
        diagnostics.removeAll()
        addDiagnostic("准备连接到 \(WsUrlBuilder.maskedString(for: url))")

        configLock.lock()
        activeCodec = settings.codec
        configLock.unlock()
        isMuted = false
        inputLevel = 0
        rttMilliseconds = nil
        serverBufferMilliseconds = nil
        sentFrames = 0
        droppedFrames = 0
        pendingSends = 0
        reconnectAttempt = 0
        reconnectScheduled = false
        serverConfirmed = false
        socketOpened = false
        helloEnqueued = false
        firstStatusLogged = false
        sinkOK = nil
        sink = ""
        requestedDevice = ""
        actualDevice = ""
        fallback = false
        sinkError = ""
        serverCodec = ""
        audioWarning = nil

        requestMicrophonePermission { [weak self] granted in
            guard let self else {
                return
            }
            guard granted else {
                self.needsSystemSettings = true
                self.failPermanently("麦克风权限被拒绝，请到系统设置中允许本 App 使用麦克风。")
                return
            }
            self.beginAudioAndConnection()
        }
    }

    func stop() {
        guard isActive || phase != .idle else {
            return
        }
        addDiagnostic("用户停止传音")
        teardown(nextPhase: .idle, detail: "填写服务器与 Token 后开始传音。")
    }

    func toggleMute() {
        guard isActive else {
            return
        }
        isMuted.toggle()
        addDiagnostic(isMuted ? "已静音：继续发送 20 ms 静音帧" : "已取消静音")
    }

    private func beginAudioAndConnection() {
        guard isActive else {
            return
        }
        statusDetail = "正在启动麦克风与 16 kHz 音频管线…"
        do {
            try audioCapture.start()
        } catch {
            failPermanently(error.localizedDescription)
            return
        }

        let configuration = URLSessionConfiguration.default
        configuration.timeoutIntervalForRequest = 15
        configuration.waitsForConnectivity = false
        let session = URLSession(
            configuration: configuration,
            delegate: self,
            delegateQueue: delegateQueue
        )
        socketSession = session

        startHeartbeat()
        addDiagnostic("音频管线已启动：16 kHz / 单声道 / 20 ms")
        connectWebSocket()
    }

    private func connectWebSocket() {
        guard isActive, !userStopped,
              let url = websocketURL,
              let settings,
              let session = socketSession
        else {
            return
        }

        closeSocket(reason: "reconnect")
        phase = .connecting
        statusDetail = "正在连接 WebSocket…"
        firstStatusLogged = false

        var request = URLRequest(url: url)
        request.timeoutInterval = 15
        request.setValue("Bearer \(settings.token)", forHTTPHeaderField: "Authorization")

        let task = session.webSocketTask(with: request)
        webSocket = task
        socketOpened = false
        helloEnqueued = false
        serverConfirmed = false
        pendingSends = 0
        lastReceivedAt = Date()
        task.resume()
        receiveNext(on: task)
    }

    private func receiveNext(on task: URLSessionWebSocketTask) {
        task.receive { [weak self] result in
            DispatchQueue.main.async {
                guard let self, self.isActive, self.webSocket === task else {
                    return
                }
                switch result {
                case let .success(message):
                    self.lastReceivedAt = Date()
                    if case let .string(text) = message {
                        self.handleText(text)
                    }
                    self.receiveNext(on: task)
                case let .failure(error):
                    self.handleTransportFailure(error)
                }
            }
        }
    }

    private func handleText(_ text: String) {
        guard let event = ServerEventParser.parse(text: text) else {
            addDiagnostic("收到无法解析的服务端文本帧")
            return
        }

        switch event {
        case let .status(status):
            applyServerStatus(status, source: "status")
        case let .pong(timestamp, status):
            if let timestamp, timestamp > 0 {
                let now = Int64(Date().timeIntervalSince1970 * 1_000)
                rttMilliseconds = Int(min(60_000, max(0, now - timestamp)))
            }
            applyServerStatus(status, source: "pong")
        case .bye:
            addDiagnostic("服务端主动结束连接")
            scheduleReconnect(reason: "服务端结束连接")
        case let .other(type):
            addDiagnostic("收到服务端消息：\(type)")
        }
    }

    private func applyServerStatus(
        _ status: ServerStatusSnapshot,
        source: String
    ) {
        lastReceivedAt = Date()
        sink = status.sink
        requestedDevice = status.requestedDevice
        actualDevice = status.actualDevice
        sinkError = status.sinkError
        if !status.codec.isEmpty {
            serverCodec = status.codec
        }
        if let statusFallback = status.fallback {
            fallback = statusFallback
        }
        if let buffer = status.bufferMilliseconds {
            serverBufferMilliseconds = buffer
        }
        if let statusSinkOK = status.sinkOK {
            sinkOK = statusSinkOK
            serverConfirmed = true
            if statusSinkOK {
                phase = .streaming
                statusDetail = fallback
                    ? "连接正常，但服务端已回退到实际声卡。请确认输入设备是否正确。"
                    : "电脑端声卡正常，音频正在写入。"
            } else {
                phase = .degraded
                statusDetail = "服务端已连接，但声卡不可用，音频不会进入电脑。请检查 VB-CABLE 与设备选择。"
            }
        } else {
            statusDetail = "已连接，但服务端状态缺少 sink_ok，暂不标记为正在传音。"
        }

        if !firstStatusLogged {
            firstStatusLogged = true
            addDiagnostic("首次收到服务端 \(source)，声卡状态已更新")
        }
    }

    private func handleCapturedSamples(_ samples: [Int16], rms: Float) {
        muteLock.lock()
        let muted = mutedForEncoding
        muteLock.unlock()

        let samplesToEncode = muted
            ? [Int16](repeating: 0, count: samples.count)
            : samples

        configLock.lock()
        let codec = activeCodec
        configLock.unlock()

        encodeQueue.async { [weak self] in
            guard let self else {
                return
            }
            let sequence = self.encodeSequence
            self.encodeSequence &+= 1
            let frame = codec == .pcm
                ? FrameProtocol.makePCMFrame(samples: samplesToEncode, sequence: sequence)
                : ImaAdpcmCodec.encodeFrame(samples: samplesToEncode, sequence: sequence)
            let level = muted ? 0 : rms
            DispatchQueue.main.async {
                self.handleEncodedFrame(frame, level: level)
            }
        }
    }

    private func handleEncodedFrame(_ frame: Data, level: Float) {
        guard isActive else {
            return
        }
        inputLevel = level
        audioWarning = nil

        guard socketOpened, helloEnqueued || serverConfirmed, let task = webSocket else {
            return
        }
        guard pendingSends < 20 else {
            droppedFrames &+= 1
            return
        }

        pendingSends += 1
        task.send(.data(frame)) { [weak self] result in
            DispatchQueue.main.async {
                guard let self else {
                    return
                }
                self.pendingSends = max(0, self.pendingSends - 1)
                switch result {
                case .success:
                    self.sentFrames &+= 1
                case let .failure(error):
                    self.handleTransportFailure(error)
                }
            }
        }
    }

    private func sendHello(on task: URLSessionWebSocketTask) {
        guard let settings else {
            return
        }
        let payload: [String: Any] = [
            "type": "hello",
            "codec": settings.codec.rawValue,
            "sample_rate": FrameProtocol.sampleRate,
            "channels": Int(FrameProtocol.channels),
            "frame_ms": FrameProtocol.frameMilliseconds,
        ]
        guard let data = try? JSONSerialization.data(withJSONObject: payload),
              let text = String(data: data, encoding: .utf8)
        else {
            scheduleReconnect(reason: "无法生成 hello")
            return
        }

        task.send(.string(text)) { [weak self] result in
            DispatchQueue.main.async {
                guard let self, self.webSocket === task, self.isActive else {
                    return
                }
                switch result {
                case .success:
                    self.helloEnqueued = true
                    if !self.serverConfirmed {
                        self.phase = .handshaking
                        self.statusDetail = "WebSocket 已连接，已发送 hello，等待服务端声卡状态。"
                    }
                    self.addDiagnostic("hello 已发送，编码 \(settings.codec.rawValue)")
                case let .failure(error):
                    self.handleTransportFailure(error)
                }
            }
        }
    }

    private func startHeartbeat() {
        heartbeatTimer?.invalidate()
        let timer = Timer(timeInterval: 3, repeats: true) { [weak self] _ in
            self?.heartbeatTick()
        }
        RunLoop.main.add(timer, forMode: .common)
        heartbeatTimer = timer
    }

    private func heartbeatTick() {
        guard isActive, !userStopped, socketOpened, let task = webSocket else {
            return
        }

        let now = Date()
        if now.timeIntervalSince(lastReceivedAt) > 12 {
            addDiagnostic("超过 12 秒未收到服务端消息，主动重连")
            scheduleReconnect(reason: "服务端心跳超时")
            return
        }

        let timestamp = Int64(now.timeIntervalSince1970 * 1_000)
        let payload: [String: Any] = [
            "type": "ping",
            "ts": timestamp,
        ]
        guard let data = try? JSONSerialization.data(withJSONObject: payload),
              let text = String(data: data, encoding: .utf8)
        else {
            return
        }
        task.send(.string(text)) { [weak self] result in
            if case let .failure(error) = result {
                DispatchQueue.main.async {
                    self?.handleTransportFailure(error)
                }
            }
        }
    }

    private func scheduleReconnect(reason: String) {
        guard isActive, !userStopped else {
            return
        }
        if reconnectScheduled {
            return
        }

        reconnectScheduled = true
        reconnectToken &+= 1
        let token = reconnectToken
        phase = .reconnecting
        statusDetail = "\(reason)，正在自动重连…"
        addDiagnostic("连接中断：\(reason)")
        closeSocket(reason: "reconnect")
        serverConfirmed = false
        rttMilliseconds = nil

        let delay = min(8, 1 << min(reconnectAttempt, 3))
        reconnectAttempt = min(3, reconnectAttempt + 1)
        DispatchQueue.main.asyncAfter(deadline: .now() + .seconds(delay)) { [weak self] in
            guard let self,
                  self.isActive,
                  !self.userStopped,
                  self.reconnectScheduled,
                  self.reconnectToken == token
            else {
                return
            }
            self.reconnectScheduled = false
            self.connectWebSocket()
        }
    }

    private func handleTransportFailure(_ error: Error) {
        guard isActive, !userStopped else {
            return
        }
        let nsError = error as NSError
        let message = nsError.localizedDescription
        if message.contains("401")
            || message.contains("403")
            || message.localizedCaseInsensitiveContains("unauthorized")
            || message.localizedCaseInsensitiveContains("forbidden")
        {
            failPermanently("WebSocket 鉴权失败，请检查 Token。\(message)")
            return
        }

        if let urlError = error as? URLError {
            switch urlError.code {
            case .secureConnectionFailed,
                 .serverCertificateUntrusted,
                 .serverCertificateHasBadDate,
                 .serverCertificateNotYetValid:
                failPermanently("WSS 证书校验失败，请检查域名证书是否受信任。\(message)")
                return
            case .badServerResponse:
                scheduleReconnect(
                    reason: "WebSocket 握手被拒绝，请检查 Token、路径（/ws 或反代路径）和 ws/wss 协议"
                )
                return
            default:
                break
            }
        }
        scheduleReconnect(reason: message.isEmpty ? "网络错误" : message)
    }

    private func handleClose(
        task: URLSessionWebSocketTask,
        code: URLSessionWebSocketTask.CloseCode,
        reason: String
    ) {
        guard isActive, !userStopped, webSocket === task else {
            return
        }

        let suffix = reason.isEmpty ? "" : "：\(reason)"
        switch code.rawValue {
        case 4000:
            failPermanently("当前连接已被另一台手机接管。\(suffix)")
        case 4001:
            failPermanently("服务端拒绝鉴权，请检查 Token。\(suffix)")
        case 4002:
            failPermanently("服务端不支持当前音频格式（必须 16 kHz / 单声道 / 20 ms）。\(suffix)")
        case 4003:
            failPermanently("音频帧早于 hello 到达，连接已停止。\(suffix)")
        case 4004:
            failPermanently("服务端判定音频帧损坏或编码不一致。\(suffix)")
        default:
            scheduleReconnect(reason: "WebSocket 已关闭（\(code.rawValue)）\(suffix)")
        }
    }

    private func handleAudioError(_ message: String) {
        guard isActive else {
            return
        }
        audioWarning = message
        addDiagnostic(message)
        if phase == .streaming || phase == .degraded {
            statusDetail = "\(message)。正在尝试恢复音频采集。"
        }
    }

    private func requestMicrophonePermission(completion: @escaping (Bool) -> Void) {
        let session = AVAudioSession.sharedInstance()
        switch session.recordPermission {
        case .granted:
            completion(true)
        case .denied:
            completion(false)
        case .undetermined:
            session.requestRecordPermission { granted in
                DispatchQueue.main.async {
                    completion(granted)
                }
            }
        @unknown default:
            completion(false)
        }
    }

    private func showValidationError(_ message: String) {
        phase = .error
        statusDetail = message
        addDiagnostic(message)
    }

    private func failPermanently(_ message: String) {
        addDiagnostic(message)
        teardown(nextPhase: .error, detail: message)
    }

    private func teardown(nextPhase: ConnectionPhase, detail: String) {
        userStopped = true
        isActive = false
        reconnectToken &+= 1
        reconnectScheduled = false
        heartbeatTimer?.invalidate()
        heartbeatTimer = nil
        closeSocket(reason: "client stop")
        socketSession?.invalidateAndCancel()
        socketSession = nil
        audioCapture.stop()
        pendingSends = 0
        socketOpened = false
        helloEnqueued = false
        serverConfirmed = false
        inputLevel = 0
        rttMilliseconds = nil
        serverBufferMilliseconds = nil
        isMuted = false
        sinkOK = nil
        sink = ""
        requestedDevice = ""
        actualDevice = ""
        fallback = false
        sinkError = ""
        serverCodec = ""
        audioWarning = nil
        phase = nextPhase
        statusDetail = detail
    }

    private func closeSocket(reason: String) {
        guard let task = webSocket else {
            return
        }
        webSocket = nil
        task.cancel(with: .goingAway, reason: Data(reason.utf8))
        socketOpened = false
        helloEnqueued = false
        pendingSends = 0
    }

    private func addDiagnostic(_ message: String) {
        let formatter = DateFormatter()
        formatter.dateFormat = "HH:mm:ss"
        diagnostics.insert("[\(formatter.string(from: Date()))] \(message)", at: 0)
        if diagnostics.count > 8 {
            diagnostics.removeLast(diagnostics.count - 8)
        }
    }
}

extension MicStreamController: URLSessionWebSocketDelegate {
    func urlSession(
        _ session: URLSession,
        webSocketTask: URLSessionWebSocketTask,
        didOpenWithProtocol protocol: String?
    ) {
        DispatchQueue.main.async { [weak self] in
            guard let self,
                  self.isActive,
                  !self.userStopped,
                  self.webSocket === webSocketTask
            else {
                return
            }
            self.socketOpened = true
            self.reconnectAttempt = 0
            self.lastReceivedAt = Date()
            self.phase = .handshaking
            self.statusDetail = "WebSocket 已连接，正在发送 hello…"
            self.sendHello(on: webSocketTask)
        }
    }

    func urlSession(
        _ session: URLSession,
        webSocketTask: URLSessionWebSocketTask,
        didCloseWith closeCode: URLSessionWebSocketTask.CloseCode,
        reason: Data?
    ) {
        let reasonText = reason.flatMap { String(data: $0, encoding: .utf8) } ?? ""
        DispatchQueue.main.async { [weak self] in
            self?.handleClose(
                task: webSocketTask,
                code: closeCode,
                reason: reasonText
            )
        }
    }

    func urlSession(
        _ session: URLSession,
        task: URLSessionTask,
        didCompleteWithError error: Error?
    ) {
        guard let error, let webSocketTask = task as? URLSessionWebSocketTask else {
            return
        }
        DispatchQueue.main.async { [weak self] in
            guard let self, self.webSocket === webSocketTask else {
                return
            }
            self.handleTransportFailure(error)
        }
    }
}
