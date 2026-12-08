import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

/// Supported AI vendors. Several speak the OpenAI Chat Completions protocol.
///
/// Base URLs are the vendors' documented public endpoints. Models can be
/// entered manually, discovered, or chosen from documented suggestions.
public enum ProviderKind: String, Codable, Sendable, Hashable, CaseIterable, Identifiable {
    case openAI
    case anthropic
    case gemini
    case xAI
    case deepSeek
    case miniMax
    case openRouter
    case ollama
    case customOpenAICompatible

    public var id: String { rawValue }

    public var displayName: String {
        switch self {
        case .openAI: "OpenAI"
        case .anthropic: "Anthropic Claude"
        case .gemini: "Google Gemini"
        case .xAI: "xAI Grok"
        case .deepSeek: "DeepSeek"
        case .miniMax: "MiniMax"
        case .openRouter: "OpenRouter"
        case .ollama: "Ollama"
        case .customOpenAICompatible: "Custom (OpenAI-compatible)"
        }
    }

    public var wireProtocol: WireProtocol {
        switch self {
        case .anthropic: .anthropicMessages
        case .gemini: .geminiGenerateContent
        default: .openAIChatCompletions
        }
    }

    public var defaultBaseURL: String {
        switch self {
        case .openAI: "https://api.openai.com/v1"
        case .anthropic: "https://api.anthropic.com/v1"
        case .gemini: "https://generativelanguage.googleapis.com/v1beta"
        case .xAI: "https://api.x.ai/v1"
        case .deepSeek: "https://api.deepseek.com/v1"
        case .miniMax: "https://api.minimax.io/v1"
        case .openRouter: "https://openrouter.ai/api/v1"
        case .ollama: "http://localhost:11434/v1"
        case .customOpenAICompatible: ""
        }
    }

    public var suggestedModelIDs: [String] {
        switch self {
        case .miniMax: ["MiniMax-M3.1-Flash", "MiniMax-M4", "MiniMax-M3"]
        default: []
        }
    }

    public var requiresAPIKey: Bool {
        switch self {
        case .ollama, .customOpenAICompatible: false
        default: true
        }
    }

    /// Whether the vendor offers a speech-to-speech realtime API Omni implements
    /// (the OpenAI Realtime WebSocket protocol). Custom gateways may proxy it.
    public var supportsRealtimeVoice: Bool {
        switch self {
        case .openAI, .customOpenAICompatible: true
        default: false
        }
    }

    /// Whether the vendor offers the OpenAI-style `/audio/speech` TTS endpoint.
    public var supportsSpeechEndpoint: Bool {
        switch self {
        case .openAI, .customOpenAICompatible: true
        default: false
        }
    }

    public var supportsSpeechOutput: Bool { self == .miniMax || supportsSpeechEndpoint }

    /// Where the user can create an API key.
    public var apiKeyPortal: URL? {
        switch self {
        case .openAI: URL(string: "https://platform.openai.com/api-keys")
        case .anthropic: URL(string: "https://console.anthropic.com/settings/keys")
        case .gemini: URL(string: "https://aistudio.google.com/apikey")
        case .xAI: URL(string: "https://console.x.ai")
        case .deepSeek: URL(string: "https://platform.deepseek.com/api_keys")
        case .miniMax: URL(string: "https://platform.minimax.io/docs/guides/quickstart-preparation")
        case .openRouter: URL(string: "https://openrouter.ai/settings/keys")
        case .ollama: URL(string: "https://ollama.com/download")
        case .customOpenAICompatible: nil
        }
    }
}

/// A user-defined HTTP header sent with every request to a provider
/// (for API gateways, organization IDs, OpenRouter attribution, …).
/// Secret values are stored in the Keychain, never in this struct.
public struct HTTPHeaderEntry: Codable, Sendable, Hashable, Identifiable {
    public var id: UUID
    public var name: String
    /// The value for non-secret headers. Empty for secret headers.
    public var value: String
    public var isSecret: Bool

    public init(id: UUID = UUID(), name: String, value: String = "", isSecret: Bool = false) {
        self.id = id
        self.name = name
        self.value = value
        self.isSecret = isSecret
    }

    /// Headers the app manages itself and that users cannot override.
    public static let reservedNames: Set<String> = [
        "host", "content-length", "content-type", "connection", "transfer-encoding",
        "authorization", "x-api-key", "x-goog-api-key", "anthropic-version", "accept",
    ]

    /// RFC 7230 token characters.
    public static func isValidName(_ name: String) -> Bool {
        guard !name.isEmpty, name.count <= 64 else { return false }
        let allowed = Set("!#$%&'*+-.^_`|~0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")
        return name.allSatisfy { allowed.contains($0) }
    }

    public static func isValidValue(_ value: String) -> Bool {
        // Check scalars, not Characters: "\r\n" is a single Character in Swift.
        value.count <= 4096 && !value.unicodeScalars.contains(where: { $0 == "\r" || $0 == "\n" || $0 == "\0" })
    }

    public var validationError: String? {
        if !Self.isValidName(name) { return "Header name “\(name)” is not a valid HTTP token." }
        if Self.reservedNames.contains(name.lowercased()) { return "Header “\(name)” is managed by Omni and cannot be overridden." }
        if !isSecret, !Self.isValidValue(value) { return "Header “\(name)” has an invalid value." }
        return nil
    }
}

/// Spending guard configured by the user. Prices are entered by the user (Omni
/// does not ship vendor price lists, which change often).
public struct SpendingLimit: Codable, Sendable, Hashable {
    public var monthlyBudgetUSD: Double?
    public var inputPricePerMillionTokensUSD: Double?
    public var outputPricePerMillionTokensUSD: Double?
    public var maxRequestsPerDay: Int?

    public init(
        monthlyBudgetUSD: Double? = nil,
        inputPricePerMillionTokensUSD: Double? = nil,
        outputPricePerMillionTokensUSD: Double? = nil,
        maxRequestsPerDay: Int? = nil
    ) {
        self.monthlyBudgetUSD = monthlyBudgetUSD
        self.inputPricePerMillionTokensUSD = inputPricePerMillionTokensUSD
        self.outputPricePerMillionTokensUSD = outputPricePerMillionTokensUSD
        self.maxRequestsPerDay = maxRequestsPerDay
    }
}

/// Everything needed to talk to one model endpoint (secrets excluded).
public struct ProviderProfile: Codable, Sendable, Hashable, Identifiable {
    public var id: UUID
    public var name: String
    public var kind: ProviderKind
    public var baseURL: String
    public var modelID: String
    public var headers: [HTTPHeaderEntry]
    public var reasoningEffort: ReasoningEffort
    public var maxOutputTokens: Int
    public var streaming: Bool
    public var timeoutSeconds: Double
    public var temperature: Double?
    public var spending: SpendingLimit
    public var supportsVision: Bool
    public var supportsTools: Bool
    /// Voice name for realtime/TTS endpoints (e.g. a voice the vendor documents).
    public var voiceName: String
    /// Optional transcription model for realtime sessions.
    public var transcriptionModelID: String
    public var realtimeProtocol: RealtimeProtocolVersion

    public init(
        id: UUID = UUID(),
        name: String,
        kind: ProviderKind,
        baseURL: String? = nil,
        modelID: String = "",
        headers: [HTTPHeaderEntry] = [],
        reasoningEffort: ReasoningEffort = .providerDefault,
        maxOutputTokens: Int = 1024,
        streaming: Bool = true,
        timeoutSeconds: Double = 60,
        temperature: Double? = nil,
        spending: SpendingLimit = SpendingLimit(),
        supportsVision: Bool = true,
        supportsTools: Bool = true,
        voiceName: String = "",
        transcriptionModelID: String = "",
        realtimeProtocol: RealtimeProtocolVersion = .ga
    ) {
        self.id = id
        self.name = name
        self.kind = kind
        self.baseURL = baseURL ?? kind.defaultBaseURL
        self.modelID = modelID
        self.headers = headers
        self.reasoningEffort = reasoningEffort
        self.maxOutputTokens = maxOutputTokens
        self.streaming = streaming
        self.timeoutSeconds = timeoutSeconds
        self.temperature = temperature
        self.spending = spending
        self.supportsVision = supportsVision
        self.supportsTools = supportsTools
        self.voiceName = voiceName
        self.transcriptionModelID = transcriptionModelID
        self.realtimeProtocol = realtimeProtocol
    }

    public var displayModel: String {
        modelID.isEmpty ? name : modelID
    }

    /// Problems that prevent this profile from being used.
    public func validationErrors(hasAPIKey: Bool) -> [String] {
        var errors: [String] = []
        if name.trimmingCharacters(in: .whitespaces).isEmpty { errors.append("Enter a name.") }
        if (try? normalizedBaseURL()) == nil { errors.append("Enter a valid base URL (https://…).") }
        if modelID.trimmingCharacters(in: .whitespaces).isEmpty { errors.append("Enter a model ID or pick one from the model list.") }
        if kind.requiresAPIKey && !hasAPIKey { errors.append("Add an API key.") }
        if maxOutputTokens < 16 || maxOutputTokens > 200_000 { errors.append("Maximum tokens must be between 16 and 200000.") }
        if timeoutSeconds < 5 || timeoutSeconds > 600 { errors.append("Timeout must be between 5 and 600 seconds.") }
        errors.append(contentsOf: headers.compactMap(\.validationError))
        return errors
    }

    /// Base URL without a trailing slash. Requires https, except for local
    /// network hosts (Ollama on a Mac or PC in the same network).
    public func normalizedBaseURL() throws -> URL {
        var text = baseURL.trimmingCharacters(in: .whitespacesAndNewlines)
        while text.hasSuffix("/") { text.removeLast() }
        guard let url = URL(string: text), let scheme = url.scheme?.lowercased(), let host = url.host, !host.isEmpty else {
            throw ProviderError.invalidBaseURL(baseURL)
        }
        guard url.user == nil, url.password == nil else { throw ProviderError.invalidBaseURL(baseURL) }
        switch scheme {
        case "https":
            return url
        case "http" where Self.isLocalNetworkHost(host):
            return url
        default:
            throw ProviderError.invalidBaseURL(baseURL)
        }
    }

    /// Hosts that may use plain http: loopback, *.local and private IPv4 ranges.
    public static func isLocalNetworkHost(_ host: String) -> Bool {
        let lower = host.lowercased()
        if lower == "localhost" || lower.hasSuffix(".local") || lower == "::1" || lower == "[::1]" { return true }
        let octets = lower.split(separator: ".").compactMap { Int($0) }
        guard octets.count == 4, octets.allSatisfy({ (0...255).contains($0) }) else { return false }
        switch (octets[0], octets[1]) {
        case (10, _), (127, _), (192, 168): return true
        case (172, let b) where (16...31).contains(b): return true
        case (169, 254): return true
        default: return false
        }
    }
}

public enum RealtimeProtocolVersion: String, Codable, Sendable, Hashable, CaseIterable {
    /// The generally available OpenAI Realtime API event schema.
    case ga
    /// The earlier beta schema (`OpenAI-Beta: realtime=v1`), for gateways that still use it.
    case beta
}

/// Secrets for a profile, resolved from the Keychain at call time.
public struct ProviderCredentials: Sendable, Hashable {
    public var apiKey: String?
    /// Secret header values keyed by header name.
    public var secretHeaderValues: [String: String]

    public init(apiKey: String? = nil, secretHeaderValues: [String: String] = [:]) {
        self.apiKey = apiKey
        self.secretHeaderValues = secretHeaderValues
    }

    public var hasAPIKey: Bool {
        !(apiKey ?? "").trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }
}

extension ProviderProfile {
    /// Builds a request with the profile's custom headers and timeout applied.
    func makeRequest(url: URL, method: String = "POST", body: JSONValue? = nil, credentials: ProviderCredentials) -> URLRequest {
        var request = URLRequest(url: url)
        request.httpMethod = method
        request.timeoutInterval = timeoutSeconds
        if let body {
            request.httpBody = body.serializedData()
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        for header in headers where header.validationError == nil {
            let value = header.isSecret ? (credentials.secretHeaderValues[header.name] ?? "") : header.value
            if !value.isEmpty { request.setValue(value, forHTTPHeaderField: header.name) }
        }
        return request
    }
}
