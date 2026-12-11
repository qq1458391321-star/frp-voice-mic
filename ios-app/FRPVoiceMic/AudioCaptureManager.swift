import AVFoundation
import Foundation

final class AudioCaptureManager {
    enum CaptureError: LocalizedError {
        case inputUnavailable
        case converterUnavailable
        case engineStartFailed(String)

        var errorDescription: String? {
            switch self {
            case .inputUnavailable:
                return "没有可用的麦克风输入"
            case .converterUnavailable:
                return "无法创建 16 kHz 单声道转换器"
            case let .engineStartFailed(message):
                return "音频引擎启动失败：\(message)"
            }
        }
    }

    var onFrame: (([Int16], Float) -> Void)?
    var onError: ((String) -> Void)?

    private let engine = AVAudioEngine()
    private let stateLock = NSLock()
    private var converter: AVAudioConverter?
    private var targetFormat: AVAudioFormat?
    private var pendingSamples: [Int16] = []
    private var running = false
    private var sessionActivated = false
    private var tapInstalled = false
    private var configurationObserver: NSObjectProtocol?
    private var interruptionObserver: NSObjectProtocol?
    private var interrupted = false
    private var lastRestartAt = Date.distantPast

    init() {
        configurationObserver = NotificationCenter.default.addObserver(
            forName: .AVAudioEngineConfigurationChange,
            object: engine,
            queue: .main
        ) { [weak self] _ in
            self?.restartAfterConfigurationChange()
        }

        interruptionObserver = NotificationCenter.default.addObserver(
            forName: AVAudioSession.interruptionNotification,
            object: AVAudioSession.sharedInstance(),
            queue: .main
        ) { [weak self] notification in
            self?.handleInterruption(notification)
        }
    }

    deinit {
        if let configurationObserver {
            NotificationCenter.default.removeObserver(configurationObserver)
        }
        if let interruptionObserver {
            NotificationCenter.default.removeObserver(interruptionObserver)
        }
        stop()
    }

    var isRunning: Bool {
        stateLock.lock()
        defer { stateLock.unlock() }
        return running
    }

    func start() throws {
        stateLock.lock()
        if running {
            stateLock.unlock()
            return
        }
        stateLock.unlock()

        do {
            try configureSession()
            try installTapAndStartEngine()
        } catch {
            stop(deactivateSession: true)
            throw error
        }
    }

    func stop(deactivateSession: Bool = true) {
        stateLock.lock()
        let shouldDeactivateSession = deactivateSession && sessionActivated
        running = false
        sessionActivated = false
        converter = nil
        targetFormat = nil
        pendingSamples.removeAll(keepingCapacity: true)
        stateLock.unlock()

        if tapInstalled {
            engine.inputNode.removeTap(onBus: 0)
            tapInstalled = false
        }
        if engine.isRunning {
            engine.stop()
        }

        if shouldDeactivateSession {
            try? AVAudioSession.sharedInstance().setActive(
                false,
                options: .notifyOthersOnDeactivation
            )
        }
    }

    private func configureSession() throws {
        let session = AVAudioSession.sharedInstance()
        try session.setCategory(
            .playAndRecord,
            mode: .measurement,
            options: [.defaultToSpeaker, .allowBluetooth]
        )
        try? session.setPreferredSampleRate(Double(FrameProtocol.sampleRate))
        try? session.setPreferredIOBufferDuration(
            Double(FrameProtocol.frameMilliseconds) / 1_000.0
        )
        try session.setActive(true)
        stateLock.lock()
        sessionActivated = true
        stateLock.unlock()
    }

    private func installTapAndStartEngine() throws {
        let inputNode = engine.inputNode
        let inputFormat = inputNode.outputFormat(forBus: 0)
        guard inputFormat.sampleRate > 0, inputFormat.channelCount > 0 else {
            throw CaptureError.inputUnavailable
        }
        guard let outputFormat = AVAudioFormat(
            commonFormat: .pcmFormatInt16,
            sampleRate: Double(FrameProtocol.sampleRate),
            channels: 1,
            interleaved: true
        ), let audioConverter = AVAudioConverter(from: inputFormat, to: outputFormat)
        else {
            throw CaptureError.converterUnavailable
        }

        audioConverter.sampleRateConverterQuality = AVAudioQuality.high.rawValue

        stateLock.lock()
        converter = audioConverter
        targetFormat = outputFormat
        pendingSamples.removeAll(keepingCapacity: true)
        running = true
        stateLock.unlock()

        inputNode.installTap(
            onBus: 0,
            bufferSize: 1_024,
            format: inputFormat
        ) { [weak self] buffer, _ in
            self?.handleInputBuffer(buffer)
        }
        tapInstalled = true

        engine.prepare()
        do {
            try engine.start()
        } catch {
            stateLock.lock()
            running = false
            stateLock.unlock()
            throw CaptureError.engineStartFailed(error.localizedDescription)
        }
    }

    private func handleInputBuffer(_ inputBuffer: AVAudioPCMBuffer) {
        var framesToEmit: [([Int16], Float)] = []
        var conversionFailure: String?

        stateLock.lock()
        guard running,
              let converter,
              let targetFormat,
              inputBuffer.frameLength > 0,
              inputBuffer.format.sampleRate > 0
        else {
            stateLock.unlock()
            return
        }

        let ratio = targetFormat.sampleRate / inputBuffer.format.sampleRate
        let capacity = AVAudioFrameCount(
            Double(inputBuffer.frameLength) * ratio
        ) + 64
        guard let converted = AVAudioPCMBuffer(
            pcmFormat: targetFormat,
            frameCapacity: capacity
        ) else {
            stateLock.unlock()
            reportError("无法分配音频转换缓冲区")
            return
        }

        var suppliedInput = false
        var conversionError: NSError?
        let status = converter.convert(
            to: converted,
            error: &conversionError
        ) { _, inputStatus in
            if suppliedInput {
                inputStatus.pointee = .noDataNow
                return nil
            }
            suppliedInput = true
            inputStatus.pointee = .haveData
            return inputBuffer
        }

        switch status {
        case .error:
            conversionFailure = conversionError?.localizedDescription ?? "未知转换错误"
        case .endOfStream:
            conversionFailure = "音频转换流意外结束"
        case .haveData, .inputRanDry:
            if converted.frameLength > 0, let channel = converted.int16ChannelData?[0] {
                let samples = UnsafeBufferPointer(
                    start: channel,
                    count: Int(converted.frameLength)
                )
                pendingSamples.append(contentsOf: samples)
                while pendingSamples.count >= FrameProtocol.sampleCount {
                    let frame = Array(pendingSamples.prefix(FrameProtocol.sampleCount))
                    pendingSamples.removeFirst(FrameProtocol.sampleCount)
                    framesToEmit.append((frame, Self.rms(of: frame)))
                }
            }
        @unknown default:
            conversionFailure = "未知音频转换状态"
        }
        stateLock.unlock()

        if let conversionFailure {
            reportError("音频转换失败：\(conversionFailure)")
        }
        for (samples, rms) in framesToEmit {
            onFrame?(samples, rms)
        }
    }

    private func restartAfterConfigurationChange() {
        guard isRunning else {
            return
        }
        let now = Date()
        guard now.timeIntervalSince(lastRestartAt) > 1.0 else {
            return
        }
        lastRestartAt = now
        do {
            stop(deactivateSession: false)
            try configureSession()
            try installTapAndStartEngine()
        } catch {
            stop(deactivateSession: false)
            reportError("音频路由变化后恢复失败：\(error.localizedDescription)")
        }
    }

    private func handleInterruption(_ notification: Notification) {
        guard let rawType = notification.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt,
              let type = AVAudioSession.InterruptionType(rawValue: rawType)
        else {
            return
        }

        switch type {
        case .began:
            interrupted = isRunning
            if interrupted {
                reportError("音频被系统中断，等待恢复")
            }
        case .ended:
            guard interrupted else {
                return
            }
            interrupted = false
            let rawOptions = notification.userInfo?[AVAudioSessionInterruptionOptionKey] as? UInt ?? 0
            let options = AVAudioSession.InterruptionOptions(rawValue: rawOptions)
            if options.contains(.shouldResume) {
                restartAfterConfigurationChange()
            }
        @unknown default:
            break
        }
    }

    private func reportError(_ message: String) {
        DispatchQueue.main.async { [weak self] in
            self?.onError?(message)
        }
    }

    private static func rms(of samples: [Int16]) -> Float {
        guard !samples.isEmpty else {
            return 0
        }
        var sum: Double = 0
        for sample in samples {
            let value = Double(sample)
            sum += value * value
        }
        return Float(min(1.0, sqrt(sum / Double(samples.count)) / 32_768.0))
    }
}
