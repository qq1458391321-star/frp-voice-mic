import Foundation

enum AudioCodec: String, CaseIterable, Identifiable {
    case adpcm
    case pcm

    var id: String { rawValue }

    var displayName: String {
        switch self {
        case .adpcm:
            return "IMA-ADPCM（省流）"
        case .pcm:
            return "PCM16（无损）"
        }
    }

    var codecID: UInt8 {
        switch self {
        case .pcm:
            return FrameProtocol.codecPCM
        case .adpcm:
            return FrameProtocol.codecADPCM
        }
    }
}

enum FrameProtocol {
    static let magic: UInt8 = 0xA1
    static let codecPCM: UInt8 = 0x01
    static let codecADPCM: UInt8 = 0x02
    static let sampleRate = 16_000
    static let channels: UInt8 = 1
    static let frameMilliseconds = 20
    static let sampleCount = 320
    static let headerSize = 10

    static func makePCMFrame(samples: [Int16], sequence: UInt32) -> Data {
        precondition(!samples.isEmpty, "PCM frame must contain samples")
        var frame = makeHeader(
            codecID: codecPCM,
            sequence: sequence,
            sampleCount: UInt32(samples.count)
        )
        frame.reserveCapacity(headerSize + samples.count * 2)
        for sample in samples {
            appendLittleEndian(UInt16(bitPattern: sample), to: &frame)
        }
        return frame
    }

    static func makeHeader(
        codecID: UInt8,
        sequence: UInt32,
        sampleCount: UInt32
    ) -> Data {
        var frame = Data(capacity: headerSize)
        frame.append(magic)
        frame.append(codecID)
        appendLittleEndian(sequence, to: &frame)
        appendLittleEndian(sampleCount, to: &frame)
        return frame
    }

    static func readUInt32LE(_ data: Data, offset: Int) -> UInt32? {
        guard offset >= 0, offset + 4 <= data.count else {
            return nil
        }
        return UInt32(data[offset])
            | (UInt32(data[offset + 1]) << 8)
            | (UInt32(data[offset + 2]) << 16)
            | (UInt32(data[offset + 3]) << 24)
    }

    static func appendLittleEndian<T: FixedWidthInteger>(
        _ value: T,
        to data: inout Data
    ) {
        var littleEndian = value.littleEndian
        withUnsafeBytes(of: &littleEndian) { rawBuffer in
            data.append(contentsOf: rawBuffer)
        }
    }
}
