import Foundation

/// Builds and parses the Shortcuts x-callback-url round trip:
///
///   shortcuts://x-callback-url/run-shortcut?name=…&input=text&text=…
///     &x-success=omni://x-callback/success/<token>
///     &x-error=omni://x-callback/error/<token>
///     &x-cancel=omni://x-callback/cancel/<token>
///
/// Shortcuts appends `result=` (success) or `errorMessage=` (error) to the
/// callback URL. A random one-time token in the path ties each callback to
/// the invocation that started it, so other apps cannot forge results.
public enum XCallbackBridge {
    public static let callbackHost = "x-callback"

    public enum Outcome: Equatable, Sendable {
        case success(String)
        case error(String)
        case cancelled
    }

    public struct Callback: Equatable, Sendable {
        public var token: String
        public var outcome: Outcome
    }

    /// RFC 3986 unreserved characters only.
    static let strictAllowed: CharacterSet = {
        var set = CharacterSet()
        set.insert(charactersIn: "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
        return set
    }()

    static func encode(_ value: String) -> String {
        value.addingPercentEncoding(withAllowedCharacters: strictAllowed) ?? ""
    }

    public static func makeToken() -> String {
        UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased()
    }

    public static func runShortcutURL(shortcutName: String, inputText: String, callbackScheme: String, token: String) -> URL? {
        guard !shortcutName.isEmpty, isValidToken(token) else { return nil }
        let base = "\(callbackScheme)://\(callbackHost)"
        let query = [
            "name=\(encode(shortcutName))",
            "input=text",
            "text=\(encode(inputText))",
            "x-success=\(encode("\(base)/success/\(token)"))",
            "x-error=\(encode("\(base)/error/\(token)"))",
            "x-cancel=\(encode("\(base)/cancel/\(token)"))",
        ].joined(separator: "&")
        return URL(string: "shortcuts://x-callback-url/run-shortcut?\(query)")
    }

    public static func isValidToken(_ token: String) -> Bool {
        token.count >= 16 && token.count <= 64 && token.allSatisfy { $0.isASCII && ($0.isLetter || $0.isNumber) }
    }

    /// Parses `omni://x-callback/<kind>/<token>?result=…`. Returns nil for
    /// unrelated URLs.
    public static func parseCallback(_ url: URL, expectedScheme: String) -> Callback? {
        guard url.scheme?.lowercased() == expectedScheme.lowercased(), url.host == callbackHost else { return nil }
        let segments = url.path.split(separator: "/").map(String.init)
        guard segments.count == 2, isValidToken(segments[1]) else { return nil }
        let items = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems ?? []
        func value(_ name: String) -> String? { items.first(where: { $0.name == name })?.value }
        switch segments[0] {
        case "success":
            return Callback(token: segments[1], outcome: .success(value("result") ?? ""))
        case "error":
            return Callback(token: segments[1], outcome: .error(value("errorMessage") ?? value("error") ?? "The Shortcut reported an error."))
        case "cancel":
            return Callback(token: segments[1], outcome: .cancelled)
        default:
            return nil
        }
    }
}

/// Matches incoming callbacks to waiting invocations.
public actor CallbackBroker {
    private var waiters: [String: CheckedContinuation<XCallbackBridge.Outcome?, Never>] = [:]
    private var early: [String: XCallbackBridge.Outcome] = [:]

    public init() {}

    /// Waits for the callback with `token`; returns nil on timeout.
    public func wait(for token: String, timeout seconds: Double) async -> XCallbackBridge.Outcome? {
        if let outcome = early.removeValue(forKey: token) { return outcome }
        let timeoutTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000))
            await self?.expire(token)
        }
        defer { timeoutTask.cancel() }
        return await withCheckedContinuation { continuation in
            waiters[token] = continuation
        }
    }

    /// Delivers a callback. Returns false if no invocation is waiting for it
    /// (stale or forged). An unmatched callback is kept briefly in case its
    /// waiter registers late, and discarded after that.
    @discardableResult
    public func deliver(_ callback: XCallbackBridge.Callback) -> Bool {
        if let continuation = waiters.removeValue(forKey: callback.token) {
            continuation.resume(returning: callback.outcome)
            return true
        }
        if early.count < 8 { early[callback.token] = callback.outcome }
        return false
    }

    public func cancelAll() {
        for (_, continuation) in waiters { continuation.resume(returning: .cancelled) }
        waiters.removeAll()
        early.removeAll()
    }

    private func expire(_ token: String) {
        waiters.removeValue(forKey: token)?.resume(returning: nil)
    }
}
