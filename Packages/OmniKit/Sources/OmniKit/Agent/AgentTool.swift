import Foundation

/// How much harm a tool can do. Drives the default confirmation policy.
public enum ToolRisk: String, Codable, Sendable, Hashable, CaseIterable, Comparable {
    /// Reads non-personal state or opens something harmless (time, battery, open an app).
    case safe
    /// Reads personal data that is sent to the AI provider (calendar, contacts).
    case privacy
    /// Acts on the user's behalf or contacts other people (call, message, smart-home).
    case sensitive
    /// Deletes or overwrites data.
    case destructive
    /// Moves money or makes purchases.
    case financial

    private var rank: Int {
        switch self {
        case .safe: 0
        case .privacy: 1
        case .sensitive: 2
        case .destructive: 3
        case .financial: 4
        }
    }

    public static func < (lhs: ToolRisk, rhs: ToolRisk) -> Bool { lhs.rank < rhs.rank }
}

/// Where a tool can run. iOS only allows some actions while Omni is in the
/// foreground (opening URLs, presenting compose sheets, running Shortcuts).
public enum ToolExecutionContext: String, Codable, Sendable, Hashable {
    case anywhere
    case foregroundOnly
}

/// User-configurable override of a tool's confirmation behavior.
public enum ConfirmationPolicy: String, Codable, Sendable, Hashable, CaseIterable {
    /// Confirm sensitive, destructive and financial actions (default).
    case automatic
    /// Always ask first.
    case always
    /// Never ask. Ignored for destructive and financial tools, and after the
    /// conversation has ingested untrusted external content.
    case never
}

public struct ToolInvocationContext: Sendable {
    public var sessionID: String
    public var isForeground: Bool
    public var localeIdentifier: String

    public init(sessionID: String, isForeground: Bool, localeIdentifier: String) {
        self.sessionID = sessionID
        self.isForeground = isForeground
        self.localeIdentifier = localeIdentifier
    }
}

/// What a tool reports back. `verified` means the tool checked that the effect
/// really happened (e.g. re-read the reminder it created), not just that the
/// API call returned without throwing.
public struct ToolOutcome: Sendable, Hashable {
    public enum Status: String, Codable, Sendable, Hashable {
        case success
        case failure
        /// The action was handed to the system/user to finish (e.g. a compose
        /// sheet was presented, or iOS asked the user to confirm a call).
        case handedOff
    }

    public var status: Status
    public var output: JSONValue
    public var summary: String
    public var verified: Bool
    /// Overrides the tool's `producesUntrustedContent` for this result.
    public var containsUntrustedContent: Bool?

    public init(status: Status, output: JSONValue = .null, summary: String, verified: Bool, containsUntrustedContent: Bool? = nil) {
        self.status = status
        self.output = output
        self.summary = summary
        self.verified = verified
        self.containsUntrustedContent = containsUntrustedContent
    }

    public static func success(_ summary: String, output: JSONValue = .null, verified: Bool = true) -> ToolOutcome {
        ToolOutcome(status: .success, output: output, summary: summary, verified: verified)
    }

    public static func failure(_ summary: String, output: JSONValue = .null) -> ToolOutcome {
        ToolOutcome(status: .failure, output: output, summary: summary, verified: false)
    }

    public static func handedOff(_ summary: String, output: JSONValue = .null) -> ToolOutcome {
        ToolOutcome(status: .handedOff, output: output, summary: summary, verified: false)
    }
}

/// A capability the agent may invoke. Implementations live in the app and
/// call real iOS frameworks.
public protocol AgentTool: Sendable {
    var spec: ToolSpec { get }
    /// Short, localized name for the Dynamic Island and logs.
    var displayName: String { get }
    var risk: ToolRisk { get }
    var executionContext: ToolExecutionContext { get }
    /// True when results include text from outside the user's control
    /// (event titles from shared calendars, Shortcut output, web content).
    var producesUntrustedContent: Bool { get }
    /// One sentence shown in the confirmation prompt, e.g. “Call Alex Chen (+1 555…)”.
    func confirmationPrompt(for arguments: JSONValue) -> String
    /// How long the executor waits for this tool. `nil` uses
    /// `AgentConfiguration.toolTimeoutSeconds`. Tools that wait for the user
    /// (compose sheets) or for another app (Shortcuts) declare their own.
    var timeoutSeconds: Double? { get }
    func execute(arguments: JSONValue, context: ToolInvocationContext) async throws -> ToolOutcome
}

extension AgentTool {
    public var name: String { spec.name }
    public var executionContext: ToolExecutionContext { .anywhere }
    public var producesUntrustedContent: Bool { false }
    public var timeoutSeconds: Double? { nil }
    public func confirmationPrompt(for arguments: JSONValue) -> String {
        "\(displayName): \(arguments.serialized())"
    }
}

/// The allowlist of tools available to a session. Only registered names can
/// ever execute; anything else a model asks for is rejected.
public struct ToolRegistry: Sendable {
    public private(set) var tools: [String: any AgentTool] = [:]
    public private(set) var policies: [String: ConfirmationPolicy] = [:]

    public init(tools: [any AgentTool] = [], policies: [String: ConfirmationPolicy] = [:]) {
        for tool in tools { register(tool) }
        self.policies = policies
    }

    public mutating func register(_ tool: any AgentTool, policy: ConfirmationPolicy? = nil) {
        tools[tool.spec.name] = tool
        if let policy { policies[tool.spec.name] = policy }
    }

    public func tool(named name: String) -> (any AgentTool)? { tools[name] }

    public func policy(for name: String) -> ConfirmationPolicy { policies[name] ?? .automatic }

    /// Specs sorted by name, for deterministic requests (helps prompt caching).
    public func specs(isForeground: Bool) -> [ToolSpec] {
        tools.values
            .filter { isForeground || $0.executionContext == .anywhere }
            .map(\.spec)
            .sorted { $0.name < $1.name }
    }

    public var names: [String] { tools.keys.sorted() }
}

/// Decides whether a call needs the user's explicit approval. Enforced in code,
/// so a model (or text injected into its context) cannot talk its way past it.
public enum ConfirmationRules {
    public enum Reason: String, Codable, Sendable, Hashable {
        case none
        case riskLevel
        case userPolicy
        case untrustedContext
    }

    public static func reason(risk: ToolRisk, policy: ConfirmationPolicy, contextIsTainted: Bool) -> Reason {
        if risk >= .destructive { return .riskLevel }
        if contextIsTainted, risk >= .sensitive { return .untrustedContext }
        switch policy {
        case .always: return .userPolicy
        case .never: return .none
        case .automatic: return risk >= .sensitive ? .riskLevel : .none
        }
    }
}
