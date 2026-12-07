import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

/// Google Gemini API (`models/{model}:streamGenerateContent`).
public struct GeminiProvider: LLMProvider {
    public let profile: ProviderProfile
    let credentials: ProviderCredentials
    let transport: HTTPTransport

    public init(profile: ProviderProfile, credentials: ProviderCredentials, transport: HTTPTransport) {
        self.profile = profile
        self.credentials = credentials
        self.transport = transport
    }

    var modelPath: String {
        let id = profile.modelID.trimmingCharacters(in: .whitespaces)
        return id.hasPrefix("models/") ? String(id.dropFirst("models/".count)) : id
    }

    /// `{base}/models/{model}:{method}` built as text, so the ":" is not escaped.
    func endpoint(base: URL, method: String, query: String? = nil) throws -> URL {
        let model = modelPath.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed.subtracting(CharacterSet(charactersIn: ":/?#"))) ?? modelPath
        var text = base.absoluteString + "/models/" + model + ":" + method
        if let query { text += "?" + query }
        guard let url = URL(string: text) else { throw ProviderError.invalidBaseURL(profile.baseURL) }
        return url
    }

    func authorizedRequest(url: URL, method: String = "POST", body: JSONValue? = nil) throws -> URLRequest {
        guard credentials.hasAPIKey, let key = credentials.apiKey?.trimmingCharacters(in: .whitespacesAndNewlines) else {
            throw ProviderError.missingAPIKey
        }
        var request = profile.makeRequest(url: url, method: method, body: body, credentials: credentials)
        request.setValue(key, forHTTPHeaderField: "x-goog-api-key")
        return request
    }

    static func thinkingBudget(for effort: ReasoningEffort) -> Int? {
        switch effort {
        case .providerDefault: nil
        case .minimal: 512
        case .low: 1024
        case .medium: 8192
        case .high: 24576
        }
    }

    public func buildBody(for request: LLMRequest) throws -> JSONValue {
        guard !modelPath.isEmpty else { throw ProviderError.missingModel }
        var body: [String: JSONValue] = ["contents": .array(Self.encodeContents(request.messages))]
        if !request.systemPrompt.isEmpty {
            body["systemInstruction"] = ["parts": [["text": .string(request.systemPrompt)]]]
        }
        if !request.tools.isEmpty, profile.supportsTools {
            body["tools"] = [[
                "functionDeclarations": .array(request.tools.map {
                    ["name": .string($0.name), "description": .string($0.description), "parameters": Self.sanitizeSchema($0.inputSchema)]
                }),
            ]]
        }
        var generation: [String: JSONValue] = ["maxOutputTokens": .number(Double(request.maxOutputTokens))]
        if let temperature = request.temperature { generation["temperature"] = .number(temperature) }
        if let budget = Self.thinkingBudget(for: request.reasoningEffort) {
            generation["thinkingConfig"] = ["thinkingBudget": .number(Double(budget))]
        }
        body["generationConfig"] = .object(generation)
        return .object(body)
    }

    /// Gemini accepts an OpenAPI-style subset of JSON Schema. Unsupported
    /// keywords (e.g. `additionalProperties`, `$schema`) are removed.
    static func sanitizeSchema(_ schema: JSONValue) -> JSONValue {
        guard case .object(let dict) = schema else { return schema }
        let allowed: Set<String> = ["type", "description", "properties", "required", "items", "enum", "format", "nullable", "minimum", "maximum", "minItems", "maxItems", "anyOf"]
        var out: [String: JSONValue] = [:]
        for (key, value) in dict where allowed.contains(key) {
            switch key {
            case "properties":
                if case .object(let props) = value {
                    out[key] = .object(props.mapValues { sanitizeSchema($0) })
                }
            case "items":
                out[key] = sanitizeSchema(value)
            case "anyOf":
                out[key] = .array((value.arrayValue ?? []).map { sanitizeSchema($0) })
            case "type":
                // ["string","null"] → "string" + nullable
                if case .array(let types) = value {
                    let nonNull = types.compactMap(\.stringValue).filter { $0 != "null" }
                    out["type"] = .string(nonNull.first ?? "string")
                    if nonNull.count != types.count { out["nullable"] = true }
                } else {
                    out[key] = value
                }
            default:
                out[key] = value
            }
        }
        return .object(out)
    }

    static func encodeContents(_ messages: [LLMMessage]) -> [JSONValue] {
        var out: [(role: String, parts: [JSONValue])] = []
        func append(role: String, parts: [JSONValue]) {
            guard !parts.isEmpty else { return }
            if let last = out.last, last.role == role {
                out[out.count - 1].parts.append(contentsOf: parts)
            } else {
                out.append((role, parts))
            }
        }
        for message in messages {
            switch message.role {
            case .user:
                var parts: [JSONValue] = []
                for part in message.parts {
                    switch part {
                    case .text(let text) where !text.isEmpty:
                        parts.append(["text": .string(text)])
                    case .image(let image):
                        parts.append(["inlineData": ["mimeType": .string(image.mimeType), "data": .string(image.data.base64EncodedString())]])
                    default:
                        break
                    }
                }
                append(role: "user", parts: parts)
            case .assistant:
                if let native = message.nativeContent, native.wireProtocol == .geminiGenerateContent, let parts = native.payload.arrayValue {
                    append(role: "model", parts: parts)
                    continue
                }
                var parts: [JSONValue] = []
                if !message.text.isEmpty { parts.append(["text": .string(message.text)]) }
                for call in message.toolCalls {
                    parts.append(["functionCall": ["name": .string(call.name), "args": call.arguments]])
                }
                append(role: "model", parts: parts)
            case .tool:
                guard let result = message.toolResult else { continue }
                let parsed = try? JSONValue.parse(result.content)
                let response: JSONValue = parsed?.objectValue != nil ? parsed! : ["result": .string(result.content)]
                var functionResponse: [String: JSONValue] = ["name": .string(result.toolName), "response": response]
                if !result.toolCallID.hasPrefix("gemini-") { functionResponse["id"] = .string(result.toolCallID) }
                append(role: "user", parts: [["functionResponse": .object(functionResponse)]])
            }
        }
        return out.map { ["role": .string($0.role), "parts": .array($0.parts)] }
    }

    public func stream(_ request: LLMRequest) -> AsyncThrowingStream<LLMStreamEvent, Error> {
        AsyncThrowingStream { continuation in
            let task = Task {
                do {
                    let base = try profile.normalizedBaseURL()
                    let body = try buildBody(for: request)
                    var accumulator = GeminiStreamAccumulator()
                    if request.stream {
                        let url = try endpoint(base: base, method: "streamGenerateContent", query: "alt=sse")
                        let urlRequest = try authorizedRequest(url: url, body: body)
                        var parser = SSEParser()
                        for try await line in try await transport.lines(for: urlRequest) {
                            try Task.checkCancellation()
                            if let event = parser.consume(line: line) {
                                for out in try accumulator.handle(chunk: try JSONValue.parse(event.data)) { continuation.yield(out) }
                            }
                        }
                        if let event = parser.finish() {
                            for out in try accumulator.handle(chunk: try JSONValue.parse(event.data)) { continuation.yield(out) }
                        }
                    } else {
                        let url = try endpoint(base: base, method: "generateContent")
                        let (data, response) = try await transport.data(for: try authorizedRequest(url: url, body: body))
                        try ensureSuccess(data, response)
                        for out in try accumulator.handle(chunk: try JSONValue.parse(data: data)) { continuation.yield(out) }
                    }
                    for out in accumulator.finish() { continuation.yield(out) }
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

    public func listModels() async throws -> [ModelInfo] {
        let base = try profile.normalizedBaseURL()
        var components = URLComponents(url: base.appendingPathComponent("models"), resolvingAgainstBaseURL: false)
        components?.queryItems = [URLQueryItem(name: "pageSize", value: "1000")]
        guard let url = components?.url else { throw ProviderError.invalidBaseURL(profile.baseURL) }
        let (data, response) = try await transport.data(for: try authorizedRequest(url: url, method: "GET"))
        try ensureSuccess(data, response)
        let json = try JSONValue.parse(data: data)
        return (json["models"]?.arrayValue ?? []).compactMap { item in
            guard let name = item["name"]?.stringValue else { return nil }
            let methods = item["supportedGenerationMethods"]?.arrayValue?.compactMap(\.stringValue) ?? ["generateContent"]
            guard methods.contains("generateContent") else { return nil }
            let id = name.hasPrefix("models/") ? String(name.dropFirst("models/".count)) : name
            return ModelInfo(id: id, displayName: item["displayName"]?.stringValue)
        }
    }
}

/// Accumulates Gemini response chunks. Raw model `parts` (including
/// `thoughtSignature`) are kept so they can be echoed back unchanged, which
/// Gemini requires for multi-turn function calling with thinking models.
struct GeminiStreamAccumulator {
    private var rawParts: [JSONValue] = []
    private var usage: TokenUsage?
    private var finishReason: String?
    private var sawFunctionCall = false
    private var callCounter = 0

    mutating func handle(chunk: JSONValue) throws -> [LLMStreamEvent] {
        if let error = chunk["error"] {
            throw ProviderError.provider(error["message"]?.stringValue ?? "Gemini error")
        }
        if let reason = chunk["promptFeedback"]?["blockReason"]?.stringValue {
            throw ProviderError.provider("The request was blocked by Gemini safety settings (\(reason)).")
        }
        var events: [LLMStreamEvent] = []
        if let meta = chunk["usageMetadata"] {
            usage = TokenUsage(
                inputTokens: meta["promptTokenCount"]?.intValue ?? 0,
                outputTokens: (meta["candidatesTokenCount"]?.intValue ?? 0) + (meta["thoughtsTokenCount"]?.intValue ?? 0)
            )
        }
        guard let candidate = chunk["candidates"]?[0] else { return events }
        if let reason = candidate["finishReason"]?.stringValue { finishReason = reason }
        for part in candidate["content"]?["parts"]?.arrayValue ?? [] {
            appendRaw(part)
            if let text = part["text"]?.stringValue {
                if part["thought"]?.boolValue == true {
                    events.append(.reasoningDelta(text))
                } else if !text.isEmpty {
                    events.append(.textDelta(text))
                }
            } else if let call = part["functionCall"] {
                sawFunctionCall = true
                callCounter += 1
                let id = call["id"]?.stringValue ?? "gemini-\(callCounter)"
                events.append(.toolCall(ToolCall(
                    id: id,
                    name: call["name"]?.stringValue ?? "",
                    arguments: call["args"] ?? .object([:])
                )))
            }
        }
        return events
    }

    /// Merges consecutive plain text parts to keep the echoed history compact.
    private mutating func appendRaw(_ part: JSONValue) {
        if let last = rawParts.last,
           let lastText = last["text"]?.stringValue, let text = part["text"]?.stringValue,
           last.objectValue?.count == 1, part.objectValue?.count == 1
        {
            rawParts[rawParts.count - 1] = ["text": .string(lastText + text)]
        } else {
            rawParts.append(part)
        }
    }

    mutating func finish() -> [LLMStreamEvent] {
        var events: [LLMStreamEvent] = [.nativeContent(NativeContent(wireProtocol: .geminiGenerateContent, payload: .array(rawParts)))]
        if let usage { events.append(.usage(usage)) }
        let reason: LLMStopReason
        if sawFunctionCall {
            reason = .toolUse
        } else {
            switch finishReason {
            case "STOP": reason = .endTurn
            case "MAX_TOKENS": reason = .maxTokens
            case "SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII": reason = .contentFilter
            default: reason = .other
            }
        }
        events.append(.finished(reason))
        return events
    }
}

/// Creates the right provider for a profile.
public enum ProviderFactory {
    public static func make(profile: ProviderProfile, credentials: ProviderCredentials, transport: HTTPTransport = URLSessionTransport()) -> any LLMProvider {
        switch profile.kind.wireProtocol {
        case .openAIChatCompletions: OpenAIChatProvider(profile: profile, credentials: credentials, transport: transport)
        case .anthropicMessages: AnthropicProvider(profile: profile, credentials: credentials, transport: transport)
        case .geminiGenerateContent: GeminiProvider(profile: profile, credentials: credentials, transport: transport)
        }
    }
}
