import Foundation
import XCTest
@testable import FRPVoiceMic

final class FrameProtocolTests: XCTestCase {
    func testPCMFrameHeaderAndLittleEndianPayload() {
        let samples: [Int16] = [0x1234, -2, 0x7FFF]
        let frame = FrameProtocol.makePCMFrame(samples: samples, sequence: 0x01020304)

        XCTAssertEqual(frame.count, 10 + samples.count * 2)
        XCTAssertEqual(Array(frame.prefix(10)), [
            0xA1, 0x01, 0x04, 0x03, 0x02, 0x01, 0x03, 0x00, 0x00, 0x00,
        ])
        XCTAssertEqual(Array(frame.suffix(6)), [
            0x34, 0x12, 0xFE, 0xFF, 0xFF, 0x7F,
        ])
        XCTAssertEqual(
            FrameProtocol.readUInt32LE(frame, offset: 2),
            0x01020304
        )
        XCTAssertEqual(
            FrameProtocol.readUInt32LE(frame, offset: 6),
            UInt32(samples.count)
        )
    }

    func testEmptyHeaderDecodingIsSafe() {
        XCTAssertNil(FrameProtocol.readUInt32LE(Data(), offset: 0))
        XCTAssertNil(FrameProtocol.readUInt32LE(Data([1, 2, 3]), offset: 0))
    }

    func testThreeHundredTwentyPCMFrameIsSixHundredFiftyBytes() {
        let samples = [Int16](repeating: 0, count: FrameProtocol.sampleCount)
        let frame = FrameProtocol.makePCMFrame(samples: samples, sequence: 1)

        XCTAssertEqual(frame.count, 650)
        XCTAssertEqual(frame[0], FrameProtocol.magic)
        XCTAssertEqual(frame[1], FrameProtocol.codecPCM)
        XCTAssertEqual(
            FrameProtocol.readUInt32LE(frame, offset: 6),
            UInt32(FrameProtocol.sampleCount)
        )
    }
}
