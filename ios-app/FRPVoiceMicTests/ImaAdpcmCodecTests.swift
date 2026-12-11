import Foundation
import XCTest
@testable import FRPVoiceMic

final class ImaAdpcmCodecTests: XCTestCase {
    func testFrameLayoutForTwentyMilliseconds() {
        let samples = [Int16](repeating: 1_000, count: FrameProtocol.sampleCount)
        let frame = ImaAdpcmCodec.encodeFrame(samples: samples, sequence: 0)

        XCTAssertEqual(frame.count, 174)
        XCTAssertEqual(Array(frame.prefix(14)), [
            0xA1, 0x02, 0x00, 0x00, 0x00, 0x00,
            0x40, 0x01, 0x00, 0x00,
            0xE8, 0x03, 0x00, 0x00,
        ])
        XCTAssertTrue(frame.dropFirst(14).allSatisfy { $0 == 0 })
    }

    func testFixedVectorMatchesAndroidByteForByte() {
        var samples = [Int16](repeating: 1_000, count: FrameProtocol.sampleCount)
        samples[1] = 1_100
        samples[2] = 900
        samples[3] = 1_200

        let frame = ImaAdpcmCodec.encodeFrame(samples: samples, sequence: 0x12345678)
        let expected = hexToBytes(
            "a1027856341240010000e8032000d2a580088008800880088008800880808080" +
            "0808080900000000000000000000000000000000000000000000000000000000" +
            "0000000000000000000000000000000000000000000000000000000000000000" +
            "0000000000000000000000000000000000000000000000000000000000000000" +
            "0000000000000000000000000000000000000000000000000000000000000000" +
            "0000000000000000000000000000"
        )
        XCTAssertEqual(frame, expected)
    }

    func testReferencePayloadDecodesToKnownSamples() throws {
        var frame = Data([0xA1, 0x02, 0x09, 0x00, 0x00, 0x00, 0x05, 0x00, 0x00, 0x00])
        frame.append(contentsOf: [0xE8, 0x03, 0x00, 0x00, 0x77, 0x77])

        let decoded = try XCTUnwrap(ImaAdpcmCodec.decodeFrame(frame))
        XCTAssertEqual(decoded, [1_000, 1_011, 1_041, 1_104, 1_240])
    }

    func testSineRoundTripStaysWithinServerTolerance() throws {
        let original: [Int16] = (0..<FrameProtocol.sampleCount).map { index in
            let radians = 2.0 * Double.pi * 440.0 * Double(index) / 16_000.0
            return Int16(12_000.0 * sin(radians))
        }
        let frame = ImaAdpcmCodec.encodeFrame(samples: original, sequence: 7)
        let decoded = try XCTUnwrap(ImaAdpcmCodec.decodeFrame(frame))

        XCTAssertEqual(frame.count, 174)
        XCTAssertEqual(decoded.count, original.count)
        let errors = zip(original, decoded).map { abs(Int($0) - Int($1)) }
        XCTAssertLessThan(errors.max() ?? Int.max, 600)
        XCTAssertLessThan(
            Double(errors.reduce(0, +)) / Double(errors.count),
            250.0
        )
    }

    private func hexToBytes(_ hex: String) -> Data {
        precondition(hex.count.isMultiple(of: 2))
        var data = Data()
        data.reserveCapacity(hex.count / 2)
        var index = hex.startIndex
        while index < hex.endIndex {
            let next = hex.index(index, offsetBy: 2)
            let byte = UInt8(hex[index..<next], radix: 16)!
            data.append(byte)
            index = next
        }
        return data
    }
}
