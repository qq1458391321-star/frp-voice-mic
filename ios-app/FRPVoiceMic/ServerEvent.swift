import Foundation

struct ServerStatusSnapshot: Equatable {
    let sink: String
    let sinkOK: Bool?
    let requestedDevice: String
    let actualDevice: String
    let fallback: Bool?
    let sinkError: String
    let codec: String
    let serverRMS: Double?
    let bufferMilliseconds: Int?

    init(json: [String: Any]) {
        sink = json["sink"] as? String ?? ""
        let sinkOKValue: Any?
        if let explicitSinkOK = json["sink_ok"] {
            sinkOKValue = explicitSinkOK
        } else {
            sinkOKValue = json["ok"]
        }
        sinkOK = Self.boolValue(sinkOKValue)
        requestedDevice = json["requested_device"] as? String ?? ""
        actualDevice = json["actual_device"] as? String ?? ""
        fallback = Self.boolValue(json["fallback"])
        sinkError = json["sink_error"] as? String ?? ""
        codec = json["codec"] as? String ?? ""
        serverRMS = Self.doubleValue(json["server_rms"])
        bufferMilliseconds = Self.intValue(json["buffer_ms"])
    }

    private static func boolValue(_ value: Any?) -> Bool? {
        if let value = value as? Bool {
            return value
        }
        if let value = value as? NSNumber {
            return value.boolValue
        }
        return nil
    }

    private static func intValue(_ value: Any?) -> Int? {
        if let value = value as? Int {
            return value
        }
        if let value = value as? NSNumber {
            return value.intValue
        }
        if let value = value as? Double {
            return Int(value.rounded())
        }
        return nil
    }

    private static func doubleValue(_ value: Any?) -> Double? {
        if let value = value as? Double {
            return value
        }
        if let value = value as? NSNumber {
            return value.doubleValue
        }
        return nil
    }
}

enum ServerEvent {
    case status(ServerStatusSnapshot)
    case pong(timestamp: Int64?, status: ServerStatusSnapshot)
    case bye
    case other(String)
}

enum ServerEventParser {
    static func parse(text: String) -> ServerEvent? {
        guard let data = text.data(using: .utf8),
              let object = try? JSONSerialization.jsonObject(with: data),
              let json = object as? [String: Any],
              let type = json["type"] as? String
        else {
            return nil
        }

        switch type {
        case "status":
            return .status(ServerStatusSnapshot(json: json))
        case "pong":
            return .pong(
                timestamp: int64Value(json["ts"]),
                status: ServerStatusSnapshot(json: json)
            )
        case "bye":
            return .bye
        default:
            return .other(type)
        }
    }

    private static func int64Value(_ value: Any?) -> Int64? {
        if let value = value as? Int64 {
            return value
        }
        if let value = value as? Int {
            return Int64(value)
        }
        if let value = value as? NSNumber {
            return value.int64Value
        }
        return nil
    }
}
