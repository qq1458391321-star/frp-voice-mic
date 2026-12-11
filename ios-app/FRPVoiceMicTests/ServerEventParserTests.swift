import Foundation
import XCTest
@testable import FRPVoiceMic

final class ServerEventParserTests: XCTestCase {
    func testStatusPayloadParsesSinkDiagnostics() throws {
        let text = """
        {"type":"status","ok":true,"sink":"CABLE Input","sink_ok":true,\
        "requested_device":"CABLE Input","actual_device":"CABLE Output",\
        "fallback":true,"sink_error":"","codec":"adpcm"}
        """
        let event = try XCTUnwrap(ServerEventParser.parse(text: text))
        guard case let .status(status) = event else {
            return XCTFail("expected status")
        }
        XCTAssertEqual(status.sink, "CABLE Input")
        XCTAssertEqual(status.sinkOK, true)
        XCTAssertEqual(status.actualDevice, "CABLE Output")
        XCTAssertEqual(status.fallback, true)
        XCTAssertEqual(status.codec, "adpcm")
    }

    func testPongPayloadParsesTimestampAndSinkState() throws {
        let text = """
        {"type":"pong","ts":1730000000000,"buffer_ms":67,\
        "ok":false,"sink":"未找到输出设备","sink_ok":false}
        """
        let event = try XCTUnwrap(ServerEventParser.parse(text: text))
        guard case let .pong(timestamp, status) = event else {
            return XCTFail("expected pong")
        }
        XCTAssertEqual(timestamp, 1_730_000_000_000)
        XCTAssertEqual(status.sinkOK, false)
        XCTAssertEqual(status.bufferMilliseconds, 67)
    }

    func testInvalidJSONIsIgnored() {
        XCTAssertNil(ServerEventParser.parse(text: "not-json"))
        XCTAssertNil(ServerEventParser.parse(text: #"{"no_type":true}"#))
    }
}
