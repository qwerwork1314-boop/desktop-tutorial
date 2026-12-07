import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

/// Anthropic Messages API (`POST /v1/messages`).
public struct AnthropicProvider: LLMProvider {
    public static let apiVersion = "2023-06-01"

    public let profile: ProviderProfile
    let credentials: ProviderCredentials
    let transport: HTTPTransport

    public init(profile: ProviderProfile, credentials: ProviderCredentials, transport: HTTPTransport) {
        self.profile = profile
        self.credentials = credentials
        self.transport = transport
    }

    func authorizedRequest(url: URL, method: String = "POST", body: JSONValue? = nil) throws -> URLRequest {
        guard credentials.hasAPIKey, let key = credentials.apiKey?.trimmingCharacters(in: .whitespacesAndNewlines) else {
            throw ProviderError.missingAPIKey
        }
        var request = profile.makeRequest(url: url, method: method, body: body, credentials: credentials)
        request.setValue(key, forHTTPHeaderField: "x-api-key")
        request.setValue(Self.apiVersion, forHTTPHeaderField: "anthropic-version")
        return request
    }

    /// Extended-thinking budget for a reasoning effort.
    static func thinkingBudget(for effort: ReasoningEffort) -> Int? {
        switch effort {
        case .providerDefault: nil
        case .minimal: 1024
        case .low: 2048
        case .medium: 8192
        case .high: 16384
        }
    }

    public func buildBody(for request: LLMRequest) throws -> JSONValue {
        guard !profile.modelID.isEmpty else { throw ProviderError.missingModel }
        var maxTokens = request.maxOutputTokens
        var body: [String: JSONValue] = [
            "model": .string(profile.modelID),
            "messages": .array(Self.encodeMessages(request.messages)),
            "stream": .bool(request.stream),
        ]
        if !request.systemPrompt.isEmpty { body["system"] = .string(request.systemPrompt) }
        if !request.tools.isEmpty, profile.supportsTools {
            body["tools"] = .array(request.tools.map {
                ["name": .string($0.name), "description": .string($0.description), "input_schema": $0.inputSchema]
            })
        }
        if let budget = Self.thinkingBudget(for: request.reasoningEffort) {
            // max_tokens must exceed the thinking budget; temperature must be unset.
            maxTokens = max(maxTokens, 0) + budget
            body["thinking"] = ["type": "enabled", "budget_tokens": .number(Double(budget))]
        } else if let temperature = request.temperature {
            body["temperature"] = .number(temperature)
        }
        body["max_tokens"] = .number(Double(maxTokens))
        return .object(body)
    }

    /// Converts the conversation. Consecutive tool results become one user
    /// message of `tool_result` blocks, as the API requires.
    static func encodeMessages(_ messages: [LLMMessage]) -> [JSONValue] {
        var out: [(role: String, blocks: [JSONValue])] = []
        func append(role: String, blocks: [JSONValue]) {
            guard !blocks.isEmpty else { return }
            if let last = out.last, last.role == role {
                out[out.count - 1].blocks.append(contentsOf: blocks)
            } else {
                out.append((role, blocks))
            }
        }
        for message in messages {
            switch message.role {
            case .user:
                var blocks: [JSONValue] = []
                for part in message.parts {
                    switch part {
                    case .text(let text) where !text.isEmpty:
                        blocks.append(["type": "text", "text": .string(text)])
                    case .image(let image):
                        blocks.append([
                            "type": "image",
                            "source": [
                                "type": "base64",
                                "media_type": .string(image.mimeType),
                                "data": .string(image.data.base64EncodedString()),
                            ],
                        ])
                    default:
                        break
                    }
                }
                append(role: "user", blocks: blocks)
            case .assistant:
                if let native = message.nativeContent, native.wireProtocol == .anthropicMessages, let blocks = native.payload.arrayValue {
                    append(role: "assistant", blocks: blocks)
                    continue
                }
                var blocks: [JSONValue] = []
                if !message.text.isEmpty { blocks.append(["type": "text", "text": .string(message.text)]) }
                for call in message.toolCalls {
                    blocks.append(["type": "tool_use", "id": .string(call.id), "name": .string(call.name), "input": call.arguments])
                }
                append(role: "assistant", blocks: blocks)
            case .tool:
                guard let result = message.toolResult else { continue }
                append(role: "user", blocks: [[
                    "type": "tool_result",
                    "tool_use_id": .string(result.toolCallID),
                    "content": .string(result.content),
                    "is_error": .bool(result.isError),
                ]])
            }
        }
        return out.map { ["role": .string($0.role), "content": .array($0.blocks)] }
    }

    public func stream(_ request: LLMRequest) -> AsyncThrowingStream<LLMStreamEvent, Error> {
        AsyncThrowingStream { continuation in
            let task = Task {
                do {
                    let base = try profile.normalizedBaseURL()
                    let urlRequest = try authorizedRequest(url: base.appendingPathComponent("messages"), body: try buildBody(for: request))
                    if request.stream {
                        var parser = SSEParser()
                        var accumulator = AnthropicStreamAccumulator()
                        for try await line in try await transport.lines(for: urlRequest) {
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
                        for out in try Self.parseMessage(try JSONValue.parse(data: data)) { continuation.yield(out) }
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

    static func parseMessage(_ json: JSONValue) throws -> [LLMStreamEvent] {
        if json["type"]?.stringValue == "error" {
            throw ProviderError.provider(json["error"]?["message"]?.stringValue ?? "Anthropic error")
        }
        let blocks = json["content"]?.arrayValue ?? []
        var events: [LLMStreamEvent] = []
        for block in blocks {
            switch block["type"]?.stringValue {
            case "text": if let t = block["text"]?.stringValue { events.append(.textDelta(t)) }
            case "thinking": if let t = block["thinking"]?.stringValue { events.append(.reasoningDelta(t)) }
            case "tool_use":
                events.append(.toolCall(ToolCall(
                    id: block["id"]?.stringValue ?? UUID().uuidString,
                    name: block["name"]?.stringValue ?? "",
                    arguments: block["input"] ?? .object([:])
                )))
            default: break
            }
        }
        events.append(.nativeContent(NativeContent(wireProtocol: .anthropicMessages, payload: .array(blocks))))
        if let usage = json["usage"] {
            events.append(.usage(TokenUsage(
                inputTokens: usage["input_tokens"]?.intValue ?? 0,
                outputTokens: usage["output_tokens"]?.intValue ?? 0
            )))
        }
        events.append(.finished(AnthropicStreamAccumulator.stopReason(json["stop_reason"]?.stringValue)))
        return events
    }

    public func listModels() async throws -> [ModelInfo] {
        let base = try profile.normalizedBaseURL()
        var components = URLComponents(url: base.appendingPathComponent("models"), resolvingAgainstBaseURL: false)
        components?.queryItems = [URLQueryItem(name: "limit", value: "1000")]
        guard let url = components?.url else { throw ProviderError.invalidBaseURL(profile.baseURL) }
        let request = try authorizedRequest(url: url, method: "GET")
        let (data, response) = try await transport.data(for: request)
        try ensureSuccess(data, response)
        let json = try JSONValue.parse(data: data)
        return (json["data"]?.arrayValue ?? []).compactMap { item in
            guard let id = item["id"]?.stringValue else { return nil }
            return ModelInfo(id: id, displayName: item["display_name"]?.stringValue)
        }
    }
}

/// Reassembles Anthropic stream events into Omni events, and rebuilds the
/// assistant content blocks (including thinking signatures) for echo-back.
struct AnthropicStreamAccumulator {
    private struct Block {
        var type: String
        var text = ""
        var thinking = ""
        var signature = ""
        var redactedData = ""
        var toolID = ""
        var toolName = ""
        var inputJSON = ""
    }

    private var blocks: [Int: Block] = [:]
    private var order: [Int] = []
    private var inputTokens = 0
    private var outputTokens = 0
    private var stopReason: LLMStopReason?

    mutating func handle(data: String) throws -> [LLMStreamEvent] {
        guard let json = try? JSONValue.parse(data) else { return [] }
        var events: [LLMStreamEvent] = []
        switch json["type"]?.stringValue {
        case "message_start":
            inputTokens = json["message"]?["usage"]?["input_tokens"]?.intValue ?? 0
            outputTokens = json["message"]?["usage"]?["output_tokens"]?.intValue ?? 0
        case "content_block_start":
            let index = json["index"]?.intValue ?? order.count
            let content = json["content_block"]
            var block = Block(type: content?["type"]?.stringValue ?? "text")
            block.toolID = content?["id"]?.stringValue ?? ""
            block.toolName = content?["name"]?.stringValue ?? ""
            block.redactedData = content?["data"]?.stringValue ?? ""
            if let text = content?["text"]?.stringValue, !text.isEmpty {
                block.text = text
                events.append(.textDelta(text))
            }
            blocks[index] = block
            order.append(index)
        case "content_block_delta":
            let index = json["index"]?.intValue ?? 0
            guard var block = blocks[index], let delta = json["delta"] else { break }
            switch delta["type"]?.stringValue {
            case "text_delta":
                let text = delta["text"]?.stringValue ?? ""
                block.text += text
                if !text.isEmpty { events.append(.textDelta(text)) }
            case "input_json_delta":
                block.inputJSON += delta["partial_json"]?.stringValue ?? ""
            case "thinking_delta":
                let text = delta["thinking"]?.stringValue ?? ""
                block.thinking += text
                if !text.isEmpty { events.append(.reasoningDelta(text)) }
            case "signature_delta":
                block.signature += delta["signature"]?.stringValue ?? ""
            default:
                break
            }
            blocks[index] = block
        case "content_block_stop":
            let index = json["index"]?.intValue ?? 0
            if let block = blocks[index], block.type == "tool_use" {
                events.append(.toolCall(ToolCall(id: block.toolID, name: block.toolName, rawArguments: block.inputJSON)))
            }
        case "message_delta":
            if let reason = json["delta"]?["stop_reason"]?.stringValue { stopReason = Self.stopReason(reason) }
            if let output = json["usage"]?["output_tokens"]?.intValue { outputTokens = output }
            if let input = json["usage"]?["input_tokens"]?.intValue, input > 0 { inputTokens = input }
        case "error":
            throw ProviderError.provider(json["error"]?["message"]?.stringValue ?? "Anthropic stream error")
        default:
            break // ping, message_stop
        }
        return events
    }

    mutating func finish() -> [LLMStreamEvent] {
        var payload: [JSONValue] = []
        for index in order {
            guard let block = blocks[index] else { continue }
            switch block.type {
            case "text":
                if !block.text.isEmpty { payload.append(["type": "text", "text": .string(block.text)]) }
            case "thinking":
                payload.append(["type": "thinking", "thinking": .string(block.thinking), "signature": .string(block.signature)])
            case "redacted_thinking":
                payload.append(["type": "redacted_thinking", "data": .string(block.redactedData)])
            case "tool_use":
                let input = (try? JSONValue.parse(block.inputJSON.isEmpty ? "{}" : block.inputJSON)) ?? .object([:])
                payload.append(["type": "tool_use", "id": .string(block.toolID), "name": .string(block.toolName), "input": input])
            default:
                break
            }
        }
        return [
            .nativeContent(NativeContent(wireProtocol: .anthropicMessages, payload: .array(payload))),
            .usage(TokenUsage(inputTokens: inputTokens, outputTokens: outputTokens)),
            .finished(stopReason ?? .other),
        ]
    }

    static func stopReason(_ raw: String?) -> LLMStopReason {
        switch raw {
        case "end_turn", "stop_sequence": .endTurn
        case "tool_use": .toolUse
        case "max_tokens": .maxTokens
        case "refusal": .contentFilter
        default: .other
        }
    }
}
