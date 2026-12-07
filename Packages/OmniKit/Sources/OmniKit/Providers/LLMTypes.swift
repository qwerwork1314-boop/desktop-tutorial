import Foundation

public enum LLMRole: String, Codable, Sendable, Hashable {
    case user
    case assistant
    case tool
}

public struct LLMImage: Codable, Sendable, Hashable {
    public var data: Data
    public var mimeType: String

    public init(data: Data, mimeType: String) {
        self.data = data
        self.mimeType = mimeType
    }
}

public enum LLMContentPart: Codable, Sendable, Hashable {
    case text(String)
    case image(LLMImage)
}

/// A tool invocation proposed by a model.
public struct ToolCall: Codable, Sendable, Hashable, Identifiable {
    public var id: String
    public var name: String
    /// Parsed arguments (an object), or `.object([:])` when parsing failed.
    public var arguments: JSONValue
    /// The raw argument text as the model produced it.
    public var rawArguments: String
    /// False when `rawArguments` was not valid JSON.
    public var argumentsAreValidJSON: Bool

    public init(id: String, name: String, rawArguments: String) {
        self.id = id
        self.name = name
        self.rawArguments = rawArguments
        let trimmed = rawArguments.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed.isEmpty {
            arguments = .object([:])
            argumentsAreValidJSON = true
        } else if let parsed = try? JSONValue.parse(trimmed) {
            arguments = parsed
            argumentsAreValidJSON = true
        } else {
            arguments = .object([:])
            argumentsAreValidJSON = false
        }
    }

    public init(id: String, name: String, arguments: JSONValue) {
        self.id = id
        self.name = name
        self.arguments = arguments
        self.rawArguments = arguments.serialized()
        self.argumentsAreValidJSON = true
    }
}

public struct ToolResultContent: Codable, Sendable, Hashable {
    public var toolCallID: String
    public var toolName: String
    public var content: String
    public var isError: Bool

    public init(toolCallID: String, toolName: String, content: String, isError: Bool) {
        self.toolCallID = toolCallID
        self.toolName = toolName
        self.content = content
        self.isError = isError
    }
}

/// Wire protocol families. Many vendors speak the OpenAI Chat Completions protocol.
public enum WireProtocol: String, Codable, Sendable, Hashable, CaseIterable {
    case openAIChatCompletions
    case anthropicMessages
    case geminiGenerateContent
}

/// Provider-native assistant content that must be sent back verbatim on the
/// next turn (Anthropic thinking blocks with signatures, Gemini thought
/// signatures). Ignored when the conversation continues with another protocol.
public struct NativeContent: Codable, Sendable, Hashable {
    public var wireProtocol: WireProtocol
    public var payload: JSONValue

    public init(wireProtocol: WireProtocol, payload: JSONValue) {
        self.wireProtocol = wireProtocol
        self.payload = payload
    }
}

public struct LLMMessage: Codable, Sendable, Hashable, Identifiable {
    public var id: UUID
    public var role: LLMRole
    public var parts: [LLMContentPart]
    public var toolCalls: [ToolCall]
    public var toolResult: ToolResultContent?
    public var nativeContent: NativeContent?

    public init(
        id: UUID = UUID(),
        role: LLMRole,
        parts: [LLMContentPart] = [],
        toolCalls: [ToolCall] = [],
        toolResult: ToolResultContent? = nil,
        nativeContent: NativeContent? = nil
    ) {
        self.id = id
        self.role = role
        self.parts = parts
        self.toolCalls = toolCalls
        self.toolResult = toolResult
        self.nativeContent = nativeContent
    }

    public static func user(_ text: String, images: [LLMImage] = []) -> LLMMessage {
        var parts: [LLMContentPart] = []
        if !text.isEmpty { parts.append(.text(text)) }
        parts.append(contentsOf: images.map { .image($0) })
        return LLMMessage(role: .user, parts: parts)
    }

    public static func assistant(_ text: String, toolCalls: [ToolCall] = [], nativeContent: NativeContent? = nil) -> LLMMessage {
        LLMMessage(role: .assistant, parts: text.isEmpty ? [] : [.text(text)], toolCalls: toolCalls, nativeContent: nativeContent)
    }

    public static func toolResult(_ result: ToolResultContent) -> LLMMessage {
        LLMMessage(role: .tool, toolResult: result)
    }

    /// Concatenated text parts.
    public var text: String {
        parts.compactMap {
            if case .text(let t) = $0 { return t }
            return nil
        }.joined()
    }

    public var images: [LLMImage] {
        parts.compactMap {
            if case .image(let image) = $0 { return image }
            return nil
        }
    }
}

/// A tool the model may call.
public struct ToolSpec: Codable, Sendable, Hashable {
    public var name: String
    public var description: String
    /// JSON Schema (an object schema) for the arguments.
    public var inputSchema: JSONValue

    public init(name: String, description: String, inputSchema: JSONValue) {
        self.name = name
        self.description = description
        self.inputSchema = inputSchema
    }
}

public enum ReasoningEffort: String, Codable, Sendable, Hashable, CaseIterable, Identifiable {
    /// Do not send any reasoning parameter; the provider's default applies.
    case providerDefault
    case minimal
    case low
    case medium
    case high

    public var id: String { rawValue }
}

public struct LLMRequest: Sendable {
    public var systemPrompt: String
    public var messages: [LLMMessage]
    public var tools: [ToolSpec]
    public var maxOutputTokens: Int
    public var reasoningEffort: ReasoningEffort
    public var temperature: Double?
    public var stream: Bool

    public init(
        systemPrompt: String,
        messages: [LLMMessage],
        tools: [ToolSpec] = [],
        maxOutputTokens: Int = 1024,
        reasoningEffort: ReasoningEffort = .providerDefault,
        temperature: Double? = nil,
        stream: Bool = true
    ) {
        self.systemPrompt = systemPrompt
        self.messages = messages
        self.tools = tools
        self.maxOutputTokens = maxOutputTokens
        self.reasoningEffort = reasoningEffort
        self.temperature = temperature
        self.stream = stream
    }
}

public struct TokenUsage: Codable, Sendable, Hashable {
    public var inputTokens: Int
    public var outputTokens: Int

    public init(inputTokens: Int = 0, outputTokens: Int = 0) {
        self.inputTokens = inputTokens
        self.outputTokens = outputTokens
    }

    public static let zero = TokenUsage()

    public static func + (lhs: TokenUsage, rhs: TokenUsage) -> TokenUsage {
        TokenUsage(inputTokens: lhs.inputTokens + rhs.inputTokens, outputTokens: lhs.outputTokens + rhs.outputTokens)
    }

    public var total: Int { inputTokens + outputTokens }
}

public enum LLMStopReason: String, Codable, Sendable, Hashable {
    case endTurn
    case toolUse
    case maxTokens
    case contentFilter
    case other
}

public enum LLMStreamEvent: Sendable, Equatable {
    case textDelta(String)
    /// Model reasoning ("thinking") text. Shown optionally, never spoken.
    case reasoningDelta(String)
    case toolCall(ToolCall)
    case usage(TokenUsage)
    case nativeContent(NativeContent)
    case finished(LLMStopReason)
}

public struct ModelInfo: Codable, Sendable, Hashable, Identifiable {
    public var id: String
    public var displayName: String?

    public init(id: String, displayName: String? = nil) {
        self.id = id
        self.displayName = displayName
    }
}

/// A chat model endpoint.
public protocol LLMProvider: Sendable {
    var profile: ProviderProfile { get }
    func stream(_ request: LLMRequest) -> AsyncThrowingStream<LLMStreamEvent, Error>
    func listModels() async throws -> [ModelInfo]
}

extension LLMProvider {
    /// Runs a request to completion and collects the result.
    public func complete(_ request: LLMRequest) async throws -> LLMCompletion {
        var completion = LLMCompletion()
        for try await event in stream(request) {
            completion.apply(event)
        }
        return completion
    }
}

/// Accumulated result of a streamed request.
public struct LLMCompletion: Sendable, Equatable {
    public var text = ""
    public var reasoning = ""
    public var toolCalls: [ToolCall] = []
    public var usage = TokenUsage.zero
    public var nativeContent: NativeContent?
    public var stopReason: LLMStopReason = .other

    public init() {}

    public mutating func apply(_ event: LLMStreamEvent) {
        switch event {
        case .textDelta(let delta): text += delta
        case .reasoningDelta(let delta): reasoning += delta
        case .toolCall(let call): toolCalls.append(call)
        case .usage(let u): usage = u
        case .nativeContent(let content): nativeContent = content
        case .finished(let reason): stopReason = reason
        }
    }
}
