import Foundation
import XCTest
@testable import FRPVoiceMic

final class WsUrlBuilderTests: XCTestCase {
    func testBareHostAndPortGetsWsPath() {
        let url = WsUrlBuilder.build(
            server: "1.2.3.4",
            port: 18_765,
            secure: false,
            token: "abc"
        )
        XCTAssertEqual(url?.absoluteString, "ws://1.2.3.4:18765/ws?token=abc")
    }

    func testExplicitURLKeepsPathAndEmbeddedPort() {
        let url = WsUrlBuilder.build(
            server: "ws://1.2.3.4:18765/ws",
            port: 9_999,
            secure: false,
            token: "abc"
        )
        XCTAssertEqual(url?.absoluteString, "ws://1.2.3.4:18765/ws?token=abc")
    }

    func testHTTPSConvertsToWSSAndPreservesQuery() {
        let url = WsUrlBuilder.build(
            server: "https://mic.example.com/ws?room=1",
            port: 443,
            secure: false,
            token: "a b"
        )
        XCTAssertEqual(
            url?.absoluteString,
            "wss://mic.example.com/ws?room=1&token=a%20b"
        )
    }

    func testTokenFieldReplacesTokenAlreadyInURL() {
        let url = WsUrlBuilder.build(
            server: "wss://mic.example.com/voice-mic?room=1&token=OLD",
            port: 443,
            secure: true,
            token: "NEW"
        )
        XCTAssertEqual(
            url?.absoluteString,
            "wss://mic.example.com/voice-mic?room=1&token=NEW"
        )
    }

    func testHostWithProxyPathGetsPort() {
        let url = WsUrlBuilder.build(
            server: "mic.example.com/voice-mic",
            port: 18_765,
            secure: false,
            token: "TOKEN"
        )
        XCTAssertEqual(
            url?.absoluteString,
            "ws://mic.example.com:18765/voice-mic?token=TOKEN"
        )
    }

    func testTokenIsMaskedForDisplay() {
        let url = URL(string: "wss://mic.example.com/voice-mic?room=1&token=SECRET")!
        XCTAssertEqual(
            WsUrlBuilder.maskedString(for: url),
            "wss://mic.example.com/voice-mic?room=1&token=***"
        )
    }

    func testEmptyServerIsRejected() {
        XCTAssertNil(
            WsUrlBuilder.build(
                server: "  ",
                port: 18_765,
                secure: false,
                token: "abc"
            )
        )
    }
}
