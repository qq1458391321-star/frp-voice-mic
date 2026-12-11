import Foundation

enum WsUrlBuilder {
    static func build(
        server: String,
        port: Int,
        secure: Bool,
        token: String
    ) -> URL? {
        var input = server.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !input.isEmpty else {
            return nil
        }

        let lowercased = input.lowercased()
        let hadExplicitScheme: Bool
        if lowercased.hasPrefix("http://") {
            input = "ws://" + String(input.dropFirst("http://".count))
            hadExplicitScheme = true
        } else if lowercased.hasPrefix("https://") {
            input = "wss://" + String(input.dropFirst("https://".count))
            hadExplicitScheme = true
        } else if lowercased.hasPrefix("ws://") {
            hadExplicitScheme = true
        } else if lowercased.hasPrefix("wss://") {
            hadExplicitScheme = true
        } else {
            input = (secure ? "wss://" : "ws://") + input
            hadExplicitScheme = false
        }

        if let fragmentIndex = input.firstIndex(of: "#") {
            input = String(input[..<fragmentIndex])
        }

        let query: String
        if let queryIndex = input.firstIndex(of: "?") {
            query = String(input[input.index(after: queryIndex)...])
            input = String(input[..<queryIndex])
        } else {
            query = ""
        }

        guard let schemeSeparator = input.range(of: "://") else {
            return nil
        }
        let scheme = String(input[..<schemeSeparator.lowerBound]).lowercased()
        guard scheme == "ws" || scheme == "wss" else {
            return nil
        }

        var authorityAndPath = String(input[schemeSeparator.upperBound...])
        guard !authorityAndPath.isEmpty else {
            return nil
        }

        let authority: String
        let path: String
        if let pathIndex = authorityAndPath.firstIndex(of: "/") {
            authority = String(authorityAndPath[..<pathIndex])
            path = String(authorityAndPath[pathIndex...])
        } else {
            authority = authorityAndPath
            path = ""
        }
        guard !authority.isEmpty else {
            return nil
        }

        var finalAuthority = authority
        if !hadExplicitScheme, !authorityHasPort(authority) {
            finalAuthority += ":\(port)"
        }

        let finalPath: String
        if path.isEmpty || path == "/" {
            finalPath = "/ws"
        } else {
            finalPath = path
        }

        let encodedToken = percentEncodeQueryValue(token)
        let preservedQuery = query
            .split(separator: "&", omittingEmptySubsequences: true)
            .filter { !$0.lowercased().hasPrefix("token=") }
            .joined(separator: "&")
        let finalQuery = preservedQuery.isEmpty
            ? "token=\(encodedToken)"
            : "\(preservedQuery)&token=\(encodedToken)"

        guard let url = URL(string: "\(scheme)://\(finalAuthority)\(finalPath)?\(finalQuery)"),
              url.host != nil
        else {
            return nil
        }
        return url
    }

    static func maskedString(for url: URL) -> String {
        let value = url.absoluteString
        guard let tokenRange = value.range(of: "token=") else {
            return value
        }
        let tail = value[tokenRange.upperBound...]
        let tokenEnd = tail.firstIndex(of: "&") ?? tail.endIndex
        return String(value[..<tokenRange.upperBound]) + "***" + String(tail[tokenEnd...])
    }

    private static func authorityHasPort(_ authority: String) -> Bool {
        if authority.hasPrefix("["), let closingBracket = authority.lastIndex(of: "]") {
            let suffix = authority[authority.index(after: closingBracket)...]
            return suffix.hasPrefix(":")
        }
        return authority.lastIndex(of: ":") != nil
    }

    private static func percentEncodeQueryValue(_ value: String) -> String {
        let allowed = CharacterSet(
            charactersIn: "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~"
        )
        return value.addingPercentEncoding(withAllowedCharacters: allowed) ?? value
    }
}
