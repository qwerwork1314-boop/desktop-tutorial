import Foundation

/// The request line and headers of an HTTP/1.1 request. The body is streamed separately.
struct HTTPRequest {
    let method: String
    let path: String
    let query: [String: String]
    /// Header names are lowercased.
    let headers: [String: String]

    init?(head: Data) {
        guard let text = String(data: head, encoding: .utf8) ?? String(data: head, encoding: .isoLatin1) else {
            return nil
        }
        var lines = text.components(separatedBy: "\r\n")
        guard !lines.isEmpty else { return nil }

        let requestLine = lines.removeFirst()
        let parts = requestLine.split(separator: " ", omittingEmptySubsequences: true)
        guard parts.count >= 2 else { return nil }
        method = parts[0].uppercased()

        let target = String(parts[1])
        if let questionMark = target.firstIndex(of: "?") {
            let rawPath = String(target[..<questionMark])
            path = rawPath.removingPercentEncoding ?? rawPath
            query = HTTPRequest.parseQuery(String(target[target.index(after: questionMark)...]))
        } else {
            path = target.removingPercentEncoding ?? target
            query = [:]
        }

        var parsedHeaders: [String: String] = [:]
        for line in lines {
            guard let colon = line.firstIndex(of: ":") else { continue }
            let name = line[..<colon].trimmingCharacters(in: .whitespaces).lowercased()
            let value = line[line.index(after: colon)...].trimmingCharacters(in: .whitespaces)
            parsedHeaders[name] = value
        }
        headers = parsedHeaders
    }

    static func parseQuery(_ string: String) -> [String: String] {
        var result: [String: String] = [:]
        for pair in string.split(separator: "&") {
            let pieces = pair.split(separator: "=", maxSplits: 1, omittingEmptySubsequences: false)
            guard let rawKey = pieces.first else { continue }
            let key = decodeQueryComponent(String(rawKey))
            let value = pieces.count > 1 ? decodeQueryComponent(String(pieces[1])) : ""
            result[key] = value
        }
        return result
    }

    private static func decodeQueryComponent(_ component: String) -> String {
        let spaced = component.replacingOccurrences(of: "+", with: " ")
        return spaced.removingPercentEncoding ?? spaced
    }
}

/// Parses `type; key=value; key2="quoted; value"` header values
/// (Content-Type, Content-Disposition).
enum HeaderParameters {
    static func parse(_ value: String) -> [String: String] {
        var result: [String: String] = [:]
        let chars = Array(value)
        var index = 0

        func skipWhitespace() {
            while index < chars.count, chars[index] == " " || chars[index] == "\t" {
                index += 1
            }
        }

        // Skip the leading token (e.g. "form-data" or "multipart/form-data").
        while index < chars.count, chars[index] != ";" {
            index += 1
        }

        while index < chars.count {
            index += 1 // skip ';'
            skipWhitespace()

            var key = ""
            while index < chars.count, chars[index] != "=", chars[index] != ";" {
                key.append(chars[index])
                index += 1
            }
            key = key.trimmingCharacters(in: .whitespaces).lowercased()

            var parsedValue = ""
            if index < chars.count, chars[index] == "=" {
                index += 1
                skipWhitespace()
                if index < chars.count, chars[index] == "\"" {
                    index += 1
                    while index < chars.count, chars[index] != "\"" {
                        // Only \" is treated as an escape so Windows-style backslashes survive.
                        if chars[index] == "\\", index + 1 < chars.count, chars[index + 1] == "\"" {
                            index += 1
                        }
                        parsedValue.append(chars[index])
                        index += 1
                    }
                    if index < chars.count { index += 1 } // closing quote
                    while index < chars.count, chars[index] != ";" {
                        index += 1
                    }
                } else {
                    while index < chars.count, chars[index] != ";" {
                        parsedValue.append(chars[index])
                        index += 1
                    }
                    parsedValue = parsedValue.trimmingCharacters(in: .whitespaces)
                }
            }
            if !key.isEmpty {
                result[key] = parsedValue
            }
        }
        return result
    }

    /// Extracts the filename from Content-Disposition parameters, preferring the
    /// RFC 5987 `filename*=UTF-8''...` form when present.
    static func fileName(from parameters: [String: String]) -> String? {
        if let extended = parameters["filename*"], let decoded = decodeExtendedValue(extended), !decoded.isEmpty {
            return decoded
        }
        guard let raw = parameters["filename"] else { return nil }
        // Browsers (WHATWG HTML spec) percent-encode only ", CR and LF; the rest is raw UTF-8.
        return raw
            .replacingOccurrences(of: "%22", with: "\"")
            .replacingOccurrences(of: "%0D", with: "")
            .replacingOccurrences(of: "%0A", with: "")
    }

    private static func decodeExtendedValue(_ value: String) -> String? {
        let pieces = value.split(separator: "'", maxSplits: 2, omittingEmptySubsequences: false)
        guard pieces.count == 3 else { return value.removingPercentEncoding }
        return String(pieces[2]).removingPercentEncoding
    }
}
