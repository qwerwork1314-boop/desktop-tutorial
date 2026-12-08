import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

/// OpenAI Chat Completions protocol: OpenAI, xAI, DeepSeek, MiniMax, OpenRouter,
/// Ollama (`/v1`) and custom OpenAI-compatible gateways.
public struct OpenAIChatProvider: LLMProvider {
    public let profile: ProviderProfile
    let credentials: ProviderCredentials
    let transport: HTTPTransport

    public init(profile: ProviderProfile, credentials: ProviderCredentials, transport: HTTPTransport) {
        self.profile = profile
        self.credentials = credentials
        self.transport = transport
    }

    // MARK: Requests

    func authorizedRequest(url: URL, method: String = "POST", body: JSONValue? = nil) throws -> URLRequest {
        if profile.kind.requiresAPIKey && !credentials.hasAPIKey { throw ProviderError.missingAPIKey }
        var request = profile.makeRequest(url: url, method: method, body: body, credentials: credentials)
        if let key = credentials.apiKey?.trimmingCharacters(in: .whitespacesAndNewlines), !key.isEmpty {
            request.setValue("Bearer \(key)", forHTTPHeaderField: "Authorization")
        }
        return request
    }

    public func buildBody(for request: LLMRequest) throws -> JSONValue {
        guard !profile.modelID.isEmpty else { throw ProviderError.missingModel }
        var body: [String: JSONValue] = [
            "model": .string(profile.modelID),
            "messages": .array(Self.encodeMessages(systemPrompt: request.systemPrompt, messages: request.messages, miniMaxScope: miniMaxScope)),
            "stream": .bool(request.stream),
        ]
        let tokenKey = profile.kind == .openAI ? "max_completion_tokens" : "max_tokens"
        body[tokenKey] = .number(Double(request.maxOutputTokens))
        if request.stream, profile.kind != .ollama, profile.kind != .customOpenAICompatible, profile.kind != .miniMax {
            body["stream_options"] = ["include_usage": true]
        }
        if !request.tools.isEmpty, profile.supportsTools {
            body["tools"] = .array(request.tools.map { tool in
                [
                    "type": "function",
                    "function": [
                        "name": .string(tool.name),
                        "description": .string(tool.description),
                        "parameters": tool.inputSchema,
                    ],
                ]
            })
            body["tool_choice"] = "auto"
        }
        if let temperature = request.temperature {
            body["temperature"] = .number(temperature)
        }
        if request.reasoningEffort != .providerDefault {
            let effort = JSONValue.string(request.reasoningEffort.rawValue)
            if profile.kind == .openRouter {
                body["reasoning"] = ["effort": effort]
            } else {
                body["reasoning_effort"] = effort
            }
        }
        return .object(body)
    }

    private var miniMaxScope: String? {
        guard profile.kind == .miniMax, let url = try? profile.normalizedBaseURL() else { return nil }
        return "\(profile.id.uuidString)|\(url.absoluteString)|\(profile.modelID)"
    }

    fileprivate static func miniMaxHistory(reasoning: String, scope: String) -> LLMStreamEvent {
        .nativeContent(NativeContent(wireProtocol: .openAIChatCompletions, payload: [
            "minimax_scope": .string(scope), "reasoning_content": .string(reasoning),
        ]))
    }

    static func encodeMessages(systemPrompt: String, messages: [LLMMessage], miniMaxScope: String? = nil) -> [JSONValue] {
        var out: [JSONValue] = []
        if !systemPrompt.isEmpty {
            out.append(["role": "system", "content": .string(systemPrompt)])
        }
        for message in messages {
            switch message.role {
            case .user:
                if message.images.isEmpty {
                    out.append(["role": "user", "content": .string(message.text)])
                } else {
                    var parts: [JSONValue] = []
                    for part in message.parts {
                        switch part {
                        case .text(let text):
                            parts.append(["type": "text", "text": .string(text)])
                        case .image(let image):
                            let url = "data:\(image.mimeType);base64,\(image.data.base64EncodedString())"
                            parts.append(["type": "image_url", "image_url": ["url": .string(url)]])
                        }
                    }
                    out.append(["role": "user", "content": .array(parts)])
                }
            case .assistant:
                var entry: [String: JSONValue] = ["role": "assistant"]
                let text = message.text
                entry["content"] = text.isEmpty ? .null : .string(text)
                if let miniMaxScope, let native = message.nativeContent,
                   native.wireProtocol == .openAIChatCompletions,
                   native.payload["minimax_scope"]?.stringValue == miniMaxScope,
                   let reasoning = native.payload["reasoning_content"]?.stringValue {
                    entry["reasoning_content"] = .string(reasoning)
                }
                if !message.toolCalls.isEmpty {
                    entry["tool_calls"] = .array(message.toolCalls.map { call in
                        [
                            "id": .string(call.id),
                            "type": "function",
                            "function": [
                                "name": .string(call.name),
                                "arguments": .string(call.argumentsAreValidJSON ? call.arguments.serialized() : call.rawArguments),
                            ],
                        ]
                    })
                }
                out.append(.object(entry))
            case .tool:
                guard let result = message.toolResult else { continue }
                out.append([
                    "role": "tool",
                    "tool_call_id": .string(result.toolCallID),
                    "content": .string(result.content),
                ])
            }
        }
        return out
    }

    // MARK: Streaming

    public func stream(_ request: LLMRequest) -> AsyncThrowingStream<LLMStreamEvent, Error> {
        AsyncThrowingStream { continuation in
            let task = Task {
                do {
                    let base = try profile.normalizedBaseURL()
                    let body = try buildBody(for: request)
                    let urlRequest = try authorizedRequest(url: base.appendingPathComponent("chat/completions"), body: body)
                    if request.stream {
                        var parser = SSEParser()
                        var accumulator = OpenAIStreamAccumulator(miniMaxScope: miniMaxScope)
                        let lines = try await transport.lines(for: urlRequest)
                        for try await line in lines {
                            try Task.checkCancellation()
                            if let event = parser.consume(line: line) {
                                for out in try accumulator.handle(data: event.data) { continuation.yield(out) }
                            }
                        }
                        if let event = parser.finish() {
                            for out in try accumulator.handle(data: event.data) { continuation.yield(out) }
                        }
                        for out in accumulator.finish() { continuation.yield(out) }
                    } else {
                        let (data, response) = try await transport.data(for: urlRequest)
                        try ensureSuccess(data, response)
                        for out in try Self.parseCompletion(data, miniMaxScope: miniMaxScope) { continuation.yield(out) }
                    }
                    continuation.finish()
                } catch is CancellationError {
                    continuation.finish(throwing: ProviderError.cancelled)
                } catch {
                    continuation.finish(throwing: error)
                }
            }
            continuation.onTermination = { _ in task.cancel() }
        }
    }

    static func parseCompletion(_ data: Data, miniMaxScope: String? = nil) throws -> [LLMStreamEvent] {
        let json = try JSONValue.parse(data: data)
        if let message = json["error"]?["message"]?.stringValue { throw ProviderError.provider(message) }
        guard let choice = json["choices"]?[0] else { throw ProviderError.decoding("Missing choices") }
        var events: [LLMStreamEvent] = []
        let message = choice["message"]
        if let reasoning = message?["reasoning_content"]?.stringValue ?? message?["reasoning"]?.stringValue, !reasoning.isEmpty {
            events.append(.reasoningDelta(reasoning))
            if let miniMaxScope { events.append(miniMaxHistory(reasoning: reasoning, scope: miniMaxScope)) }
        }
        if let content = message?["content"]?.stringValue, !content.isEmpty {
            events.append(.textDelta(content))
        }
        for (index, call) in (message?["tool_calls"]?.arrayValue ?? []).enumerated() {
            let id = call["id"]?.stringValue ?? "call_\(index)"
            let name = call["function"]?["name"]?.stringValue ?? ""
            let arguments = call["function"]?["arguments"]
            let raw = arguments?.stringValue ?? arguments?.serialized() ?? ""
            events.append(.toolCall(ToolCall(id: id, name: name, rawArguments: raw)))
        }
        if let usage = json["usage"] {
            events.append(.usage(TokenUsage(
                inputTokens: usage["prompt_tokens"]?.intValue ?? 0,
                outputTokens: usage["completion_tokens"]?.intValue ?? 0
            )))
        }
        events.append(.finished(OpenAIStreamAccumulator.stopReason(choice["finish_reason"]?.stringValue)))
        return events
    }

    // MARK: Models

    public func listModels() async throws -> [ModelInfo] {
        let base = try profile.normalizedBaseURL()
        let request = try authorizedRequest(url: base.appendingPathComponent("models"), method: "GET")
        let (data, response) = try await transport.data(for: request)
        try ensureSuccess(data, response)
        let json = try JSONValue.parse(data: data)
        let items = json["data"]?.arrayValue ?? json["models"]?.arrayValue ?? []
        let models = items.compactMap { item -> ModelInfo? in
            guard let id = item["id"]?.stringValue ?? item["name"]?.stringValue ?? item["model"]?.stringValue else { return nil }
            return ModelInfo(id: id, displayName: item["name"]?.stringValue)
        }
        return models.sorted { $0.id.localizedStandardCompare($1.id) == .orderedAscending }
    }
}

/// Reassembles streamed Chat Completions chunks, including tool calls whose
/// arguments arrive in fragments keyed by `index`.
struct OpenAIStreamAccumulator {
    private struct PartialCall {
        var id: String = ""
        var name: String = ""
        var arguments: String = ""
    }

    private var calls: [Int: PartialCall] = [:]
    private var usage: TokenUsage?
    private var stopReason: LLMStopReason?
    private var emittedCalls = false
    private var done = false
    let miniMaxScope: String?
    private var miniMaxReasoning = ""

    init(miniMaxScope: String? = nil) {
        self.miniMaxScope = miniMaxScope
    }

    mutating func handle(data: String) throws -> [LLMStreamEvent] {
        let trimmed = data.trimmingCharacters(in: .whitespaces)
        if trimmed == "[DONE]" {
            done = true
            return []
        }
        guard let json = try? JSONValue.parse(trimmed) else { return [] }
        if let error = json["error"] {
            throw ProviderError.provider(error["message"]?.stringValue ?? error.serialized())
        }
        var events: [LLMStreamEvent] = []
        if let u = json["usage"], u.objectValue != nil {
            usage = TokenUsage(
                inputTokens: u["prompt_tokens"]?.intValue ?? 0,
                outputTokens: u["completion_tokens"]?.intValue ?? 0
            )
        }
        for choice in json["choices"]?.arrayValue ?? [] {
            let delta = choice["delta"]
            if let reasoning = delta?["reasoning_content"]?.stringValue ?? delta?["reasoning"]?.stringValue, !reasoning.isEmpty {
                events.append(.reasoningDelta(reasoning))
                if miniMaxScope != nil { miniMaxReasoning += reasoning }
            }
            if let content = delta?["content"]?.stringValue, !content.isEmpty {
                events.append(.textDelta(content))
            }
            for fragment in delta?["tool_calls"]?.arrayValue ?? [] {
                let index = fragment["index"]?.intValue ?? calls.count
                var partial = calls[index] ?? PartialCall()
                if let id = fragment["id"]?.stringValue, !id.isEmpty { partial.id = id }
                if let name = fragment["function"]?["name"]?.stringValue, !name.isEmpty { partial.name += name }
                if let args = fragment["function"]?["arguments"]?.stringValue { partial.arguments += args }
                calls[index] = partial
            }
            if let reason = choice["finish_reason"]?.stringValue {
                stopReason = Self.stopReason(reason)
            }
        }
        return events
    }

    mutating func finish() -> [LLMStreamEvent] {
        var events: [LLMStreamEvent] = []
        if !emittedCalls {
            emittedCalls = true
            for index in calls.keys.sorted() {
                guard let partial = calls[index], !partial.name.isEmpty else { continue }
                let id = partial.id.isEmpty ? "call_\(index)" : partial.id
                events.append(.toolCall(ToolCall(id: id, name: partial.name, rawArguments: partial.arguments)))
            }
        }
        if let usage { events.append(.usage(usage)) }
        if let miniMaxScope, !miniMaxReasoning.isEmpty {
            events.append(OpenAIChatProvider.miniMaxHistory(reasoning: miniMaxReasoning, scope: miniMaxScope))
        }
        let reason = stopReason ?? (calls.isEmpty ? .endTurn : .toolUse)
        events.append(.finished(calls.isEmpty ? reason : .toolUse))
        return events
    }

    static func stopReason(_ raw: String?) -> LLMStopReason {
        switch raw {
        case "stop": .endTurn
        case "tool_calls", "function_call": .toolUse
        case "length": .maxTokens
        case "content_filter": .contentFilter
        default: .other
        }
    }
}
