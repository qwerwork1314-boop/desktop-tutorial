import Foundation

/// One Server-Sent Event.
public struct SSEEvent: Sendable, Equatable {
    public var event: String?
    public var data: String
    public var id: String?

    public init(event: String? = nil, data: String, id: String? = nil) {
        self.event = event
        self.data = data
        self.id = id
    }
}

/// Incremental, spec-compliant Server-Sent Events parser
/// (https://html.spec.whatwg.org/multipage/server-sent-events.html).
///
/// Feed it lines *including empty lines* (see `LineSplitter`); an empty line
/// dispatches the pending event. Comment lines (": keep-alive") are ignored,
/// multi-line `data:` fields are joined with "\n".
public struct SSEParser: Sendable {
    private var eventName: String?
    private var dataLines: [String] = []
    private var lastEventID: String?

    public init() {}

    public mutating func consume(line rawLine: String) -> SSEEvent? {
        let line = rawLine.hasSuffix("\r") ? String(rawLine.dropLast()) : rawLine
        if line.isEmpty {
            return dispatch()
        }
        if line.hasPrefix(":") {
            return nil
        }
        let field: Substring
        var value: Substring
        if let colon = line.firstIndex(of: ":") {
            field = line[..<colon]
            value = line[line.index(after: colon)...]
            if value.hasPrefix(" ") { value = value.dropFirst() }
        } else {
            field = Substring(line)
            value = ""
        }
        switch field {
        case "data": dataLines.append(String(value))
        case "event": eventName = String(value)
        case "id": if !value.contains("\0") { lastEventID = String(value) }
        default: break // "retry" and unknown fields are ignored
        }
        return nil
    }

    /// Flushes a trailing event when the stream ends without a final blank line.
    public mutating func finish() -> SSEEvent? {
        dispatch()
    }

    private mutating func dispatch() -> SSEEvent? {
        defer {
            dataLines.removeAll(keepingCapacity: true)
            eventName = nil
        }
        guard !dataLines.isEmpty else { return nil }
        return SSEEvent(event: eventName, data: dataLines.joined(separator: "\n"), id: lastEventID)
    }
}

/// Splits a byte stream into lines on "\n", "\r\n" or "\r", preserving empty
/// lines (unlike `URLSession.AsyncBytes.lines`, which drops them and would
/// break SSE event boundaries).
public struct LineSplitter: Sendable {
    private var buffer: [UInt8] = []
    private var lastWasCR = false

    public init() {}

    /// Appends one byte; returns a completed line if this byte ended one.
    public mutating func append(_ byte: UInt8) -> String? {
        if lastWasCR {
            lastWasCR = false
            if byte == 0x0A { return nil } // "\r\n": line already emitted on "\r"
        }
        switch byte {
        case 0x0A:
            return flushLine()
        case 0x0D:
            lastWasCR = true
            return flushLine()
        default:
            buffer.append(byte)
            return nil
        }
    }

    public mutating func append(contentsOf bytes: some Sequence<UInt8>) -> [String] {
        var lines: [String] = []
        for byte in bytes {
            if let line = append(byte) { lines.append(line) }
        }
        return lines
    }

    /// Returns any trailing partial line at end of stream.
    public mutating func finish() -> String? {
        guard !buffer.isEmpty else { return nil }
        return flushLine()
    }

    private mutating func flushLine() -> String {
        let line = String(decoding: buffer, as: UTF8.self)
        buffer.removeAll(keepingCapacity: true)
        return line
    }
}
