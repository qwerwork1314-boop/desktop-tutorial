import Foundation

/// Decides which URLs the agent may open. Models never get to open arbitrary
/// schemes: web pages must be http(s), app links must use an allowlisted scheme,
/// and phone/message/Shortcuts URLs are only produced by dedicated tools.
public struct URLSafetyPolicy: Sendable {
    public enum Verdict: Equatable, Sendable {
        case allow(URL)
        case requireConfirmation(URL, reason: String)
        case reject(String)
    }

    /// Schemes the agent may never open directly through generic "open" tools.
    public static let blockedSchemes: Set<String> = [
        "javascript", "data", "file", "about", "blob", "vbscript",
        "tel", "telprompt", "sms", "mailto", "facetime", "facetime-audio",
        "shortcuts", "prefs", "app-prefs", "app-settings", "itms-services",
    ]

    public var allowedAppSchemes: Set<String>
    public var maxLength: Int

    public init(allowedAppSchemes: Set<String>, maxLength: Int = 2048) {
        self.allowedAppSchemes = Set(allowedAppSchemes.map { $0.lowercased() })
        self.maxLength = maxLength
    }

    public func evaluateWebURL(_ raw: String) -> Verdict {
        let text = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        if let problem = basicProblem(text) { return .reject(problem) }
        guard let components = URLComponents(string: text), let scheme = components.scheme?.lowercased() else {
            return .reject("Not a valid URL.")
        }
        guard scheme == "https" || scheme == "http" else {
            return .reject("Only web addresses (https) can be opened with this action.")
        }
        guard let host = components.host?.lowercased(), !host.isEmpty, let url = components.url else {
            return .reject("The URL has no host.")
        }
        if components.user != nil || components.password != nil {
            return .reject("URLs with embedded credentials are not allowed.")
        }
        if host == "localhost" || Self.isIPAddress(host) {
            return .requireConfirmation(url, reason: "The link points to a numeric or local address.")
        }
        // Foundation may return the host punycode-encoded ("xn--…") or decoded to
        // Unicode depending on platform, so check for both.
        let authority = text.lowercased().split(separator: "/", maxSplits: 3).dropFirst().first ?? ""
        if host.split(separator: ".").contains(where: { $0.hasPrefix("xn--") })
            || authority.contains("xn--")
            || host.unicodeScalars.contains(where: { !$0.isASCII }) {
            return .requireConfirmation(url, reason: "The domain uses international characters that can imitate other sites.")
        }
        if scheme == "http" {
            return .requireConfirmation(url, reason: "The page is not encrypted (http).")
        }
        return .allow(url)
    }

    public func evaluateAppURL(_ raw: String) -> Verdict {
        let text = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        if let problem = basicProblem(text) { return .reject(problem) }
        guard let url = URL(string: text), let scheme = url.scheme?.lowercased() else {
            return .reject("Not a valid app link.")
        }
        if Self.blockedSchemes.contains(scheme) {
            return .reject("“\(scheme):” links can only be used by their dedicated actions.")
        }
        if scheme == "http" || scheme == "https" {
            return evaluateWebURL(text)
        }
        guard allowedAppSchemes.contains(scheme) else {
            return .reject("The app scheme “\(scheme)” is not in Omni's allowlist. Add the app in Settings › Apps.")
        }
        return .allow(url)
    }

    private func basicProblem(_ text: String) -> String? {
        if text.isEmpty { return "The URL is empty." }
        if text.count > maxLength { return "The URL is too long." }
        if text.unicodeScalars.contains(where: { $0.properties.generalCategory == .control || $0 == " " }) {
            return "The URL contains spaces or control characters."
        }
        return nil
    }

    static func isIPAddress(_ host: String) -> Bool {
        if host.contains(":") { return true } // IPv6 literal
        let parts = host.split(separator: ".", omittingEmptySubsequences: false)
        return parts.count == 4 && parts.allSatisfy { Int($0).map { (0...255).contains($0) } ?? false }
    }
}
