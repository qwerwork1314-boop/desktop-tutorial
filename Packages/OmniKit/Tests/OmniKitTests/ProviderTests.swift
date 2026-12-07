import Foundation
import Testing
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif
@testable import OmniKit

private func profile(_ kind: ProviderKind, model: String = "test-model", stream: Bool = true) -> ProviderProfile {
    var p = ProviderProfile(name: kind.displayName, kind: kind, modelID: model, maxOutputTokens: 500, streaming: stream)
    p.headers = [HTTPHeaderEntry(name: "X-Title", value: "Omni"), HTTPHeaderEntry(name: "X-Gateway-Key", isSecret: true)]
    return p
}

private let creds = ProviderCredentials(apiKey: "sk-test", secretHeaderValues: ["X-Gateway-Key": "secret-value"])
private let weatherTool = ToolSpec(
    name: "get_weather",
    description: "Weather",
    inputSchema: ["type": "object", "properties": ["city": ["type": "string"]], "required": ["city"], "additionalProperties": false]
)

@Suite struct OpenAIChatProviderTests {
    @Test func requestBodyAndHeaders() async throws {
        let transport = MockTransport(sse: sse([#"{"choices":[{"delta":{"content":"Hi"},"finish_reason":"stop"}]}"#], done: true))
        let provider = OpenAIChatProvider(profile: profile(.openAI), credentials: creds, transport: transport)
        let request = LLMRequest(systemPrompt: "Be brief", messages: [.user("Hello")], tools: [weatherTool], maxOutputTokens: 300, reasoningEffort: .low)
        let completion = try await provider.complete(request)
        #expect(completion.text == "Hi")
        #expect(completion.stopReason == .endTurn)

        let sent = try #require(transport.requests.first)
        #expect(sent.url?.absoluteString == "https://api.openai.com/v1/chat/completions")
        #expect(sent.value(forHTTPHeaderField: "Authorization") == "Bearer sk-test")
        #expect(sent.value(forHTTPHeaderField: "X-Title") == "Omni")
        #expect(sent.value(forHTTPHeaderField: "X-Gateway-Key") == "secret-value")
        let body = try #require(transport.lastBody)
        #expect(body["model"] == "test-model")
        #expect(body["max_completion_tokens"] == 300)
        #expect(body["max_tokens"] == nil)
        #expect(body["reasoning_effort"] == "low")
        #expect(body["stream_options"]?["include_usage"] == true)
        #expect(body["messages"]?[0]?["role"] == "system")
        #expect(body["tools"]?[0]?["function"]?["name"] == "get_weather")
    }

    @Test func compatibleVendorsUseMaxTokensAndOpenRouterReasoning() throws {
        let deepseek = OpenAIChatProvider(profile: profile(.deepSeek), credentials: creds, transport: MockTransport(json: "{}"))
        let body = try deepseek.buildBody(for: LLMRequest(systemPrompt: "", messages: [.user("x")], maxOutputTokens: 42))
        #expect(body["max_tokens"] == 42)
        #expect(body["reasoning_effort"] == nil)

        let router = OpenAIChatProvider(profile: profile(.openRouter), credentials: creds, transport: MockTransport(json: "{}"))
        let routerBody = try router.buildBody(for: LLMRequest(systemPrompt: "", messages: [.user("x")], reasoningEffort: .high))
        #expect(routerBody["reasoning"]?["effort"] == "high")
    }

    @Test func streamedToolCallFragmentsAreReassembled() async throws {
        let chunks = [
            #"{"choices":[{"delta":{"role":"assistant","tool_calls":[{"index":0,"id":"call_1","type":"function","function":{"name":"get_weather","arguments":""}}]}}]}"#,
            #"{"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"{\"ci"}}]}}]}"#,
            #"{"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"ty\":\"Taipei\"}"}}]}}]}"#,
            #"{"choices":[{"delta":{},"finish_reason":"tool_calls"}]}"#,
            #"{"choices":[],"usage":{"prompt_tokens":12,"completion_tokens":7}}"#,
        ]
        let transport = MockTransport(sse: sse(chunks, done: true))
        let provider = OpenAIChatProvider(profile: profile(.xAI), credentials: creds, transport: transport)
        let completion = try await provider.complete(LLMRequest(systemPrompt: "", messages: [.user("weather?")], tools: [weatherTool]))
        #expect(completion.toolCalls.count == 1)
        #expect(completion.toolCalls[0].id == "call_1")
        #expect(completion.toolCalls[0].arguments == ["city": "Taipei"])
        #expect(completion.stopReason == .toolUse)
        #expect(completion.usage == TokenUsage(inputTokens: 12, outputTokens: 7))
    }

    @Test func reasoningContentIsSeparatedFromText() async throws {
        let chunks = [
            #"{"choices":[{"delta":{"reasoning_content":"thinking..."}}]}"#,
            #"{"choices":[{"delta":{"content":"Answer"},"finish_reason":"stop"}]}"#,
        ]
        let provider = OpenAIChatProvider(profile: profile(.deepSeek), credentials: creds, transport: MockTransport(sse: sse(chunks, done: true)))
        let completion = try await provider.complete(LLMRequest(systemPrompt: "", messages: [.user("q")]))
        #expect(completion.reasoning == "thinking...")
        #expect(completion.text == "Answer")
    }

    @Test func streamErrorPayloadThrows() async {
        let provider = OpenAIChatProvider(profile: profile(.openRouter), credentials: creds, transport: MockTransport(sse: sse([#"{"error":{"message":"Rate limited"}}"#])))
        await #expect(throws: ProviderError.provider("Rate limited")) {
            _ = try await provider.complete(LLMRequest(systemPrompt: "", messages: [.user("q")]))
        }
    }

    @Test func httpErrorsCarryProviderMessage() async {
        let transport = MockTransport(response: .init(status: 401, body: Data(#"{"error":{"message":"Invalid API key"}}"#.utf8)))
        let provider = OpenAIChatProvider(profile: profile(.openAI), credentials: creds, transport: transport)
        await #expect(throws: ProviderError.http(status: 401, message: "Invalid API key")) {
            _ = try await provider.complete(LLMRequest(systemPrompt: "", messages: [.user("q")]))
        }
    }

    @Test func missingKeyIsReportedBeforeAnyRequest() async {
        let transport = MockTransport(json: "{}")
        let provider = OpenAIChatProvider(profile: profile(.openAI), credentials: ProviderCredentials(), transport: transport)
        await #expect(throws: ProviderError.missingAPIKey) {
            _ = try await provider.complete(LLMRequest(systemPrompt: "", messages: [.user("q")]))
        }
        #expect(transport.requests.isEmpty)
    }

    @Test func ollamaNeedsNoKeyAndOmitsStreamOptions() throws {
        var p = profile(.ollama)
        p.baseURL = "http://192.168.1.20:11434/v1"
        let provider = OpenAIChatProvider(profile: p, credentials: ProviderCredentials(), transport: MockTransport(json: "{}"))
        let body = try provider.buildBody(for: LLMRequest(systemPrompt: "", messages: [.user("x")]))
        #expect(body["stream_options"] == nil)
        let request = try provider.authorizedRequest(url: try p.normalizedBaseURL())
        #expect(request.value(forHTTPHeaderField: "Authorization") == nil)
    }

    @Test func nonStreamingResponseIsParsed() async throws {
        let json = #"{"choices":[{"message":{"role":"assistant","content":null,"tool_calls":[{"id":"c9","type":"function","function":{"name":"get_weather","arguments":"{\"city\":\"Tokyo\"}"}}]},"finish_reason":"tool_calls"}],"usage":{"prompt_tokens":5,"completion_tokens":3}}"#
        let provider = OpenAIChatProvider(profile: profile(.openAI, stream: false), credentials: creds, transport: MockTransport(json: json))
        let completion = try await provider.complete(LLMRequest(systemPrompt: "", messages: [.user("q")], stream: false))
        #expect(completion.toolCalls.first?.arguments == ["city": "Tokyo"])
        #expect(completion.usage.total == 8)
    }

    @Test func conversationEncodingIncludesToolTurnsAndImages() {
        let image = LLMImage(data: Data([1, 2, 3]), mimeType: "image/png")
        let call = ToolCall(id: "c1", name: "get_weather", arguments: ["city": "Paris"])
        let messages: [LLMMessage] = [
            .user("What is this?", images: [image]),
            .assistant("", toolCalls: [call]),
            .toolResult(ToolResultContent(toolCallID: "c1", toolName: "get_weather", content: "{\"temp\":20}", isError: false)),
        ]
        let encoded = OpenAIChatProvider.encodeMessages(systemPrompt: "", messages: messages)
        #expect(encoded[0]["content"]?[1]?["image_url"]?["url"] == "data:image/png;base64,AQID")
        #expect(encoded[1]["content"] == .null)
        #expect(encoded[1]["tool_calls"]?[0]?["function"]?["arguments"] == #"{"city":"Paris"}"#)
        #expect(encoded[2]["role"] == "tool")
        #expect(encoded[2]["tool_call_id"] == "c1")
    }

    @Test func modelDiscovery() async throws {
        let transport = MockTransport(json: #"{"data":[{"id":"model-b"},{"id":"model-a"}]}"#)
        let provider = OpenAIChatProvider(profile: profile(.openAI), credentials: creds, transport: transport)
        let models = try await provider.listModels()
        #expect(models.map(\.id) == ["model-a", "model-b"])
        #expect(transport.requests.first?.httpMethod == "GET")
        #expect(transport.requests.first?.url?.absoluteString == "https://api.openai.com/v1/models")
    }
}

@Suite struct AnthropicProviderTests {
    @Test func encodingMergesToolResultsIntoOneUserMessage() {
        let c1 = ToolCall(id: "t1", name: "a", arguments: [:])
        let c2 = ToolCall(id: "t2", name: "b", arguments: ["x": 1])
        let encoded = AnthropicProvider.encodeMessages([
            .user("do both"),
            .assistant("Working", toolCalls: [c1, c2]),
            .toolResult(ToolResultContent(toolCallID: "t1", toolName: "a", content: "ok", isError: false)),
            .toolResult(ToolResultContent(toolCallID: "t2", toolName: "b", content: "fail", isError: true)),
        ])
        #expect(encoded.count == 3)
        #expect(encoded[1]["content"]?[1]?["type"] == "tool_use")
        #expect(encoded[2]["role"] == "user")
        #expect(encoded[2]["content"]?.arrayValue?.count == 2)
        #expect(encoded[2]["content"]?[1]?["is_error"] == true)
    }

    @Test func thinkingBudgetRaisesMaxTokensAndDropsTemperature() throws {
        let provider = AnthropicProvider(profile: profile(.anthropic), credentials: creds, transport: MockTransport(json: "{}"))
        let body = try provider.buildBody(for: LLMRequest(systemPrompt: "S", messages: [.user("x")], maxOutputTokens: 1000, reasoningEffort: .medium, temperature: 0.7))
        #expect(body["thinking"]?["budget_tokens"] == 8192)
        #expect(body["max_tokens"] == 9192)
        #expect(body["temperature"] == nil)
        #expect(body["system"] == "S")
    }

    @Test func streamWithThinkingAndToolUseIsEchoable() async throws {
        let events = [
            #"{"type":"message_start","message":{"usage":{"input_tokens":20,"output_tokens":1}}}"#,
            #"{"type":"content_block_start","index":0,"content_block":{"type":"thinking","thinking":""}}"#,
            #"{"type":"content_block_delta","index":0,"delta":{"type":"thinking_delta","thinking":"Need weather."}}"#,
            #"{"type":"content_block_delta","index":0,"delta":{"type":"signature_delta","signature":"sig123"}}"#,
            #"{"type":"content_block_stop","index":0}"#,
            #"{"type":"content_block_start","index":1,"content_block":{"type":"text","text":""}}"#,
            #"{"type":"content_block_delta","index":1,"delta":{"type":"text_delta","text":"Checking."}}"#,
            #"{"type":"content_block_stop","index":1}"#,
            #"{"type":"content_block_start","index":2,"content_block":{"type":"tool_use","id":"toolu_1","name":"get_weather","input":{}}}"#,
            #"{"type":"content_block_delta","index":2,"delta":{"type":"input_json_delta","partial_json":"{\"city\": \"Os"}}"#,
            #"{"type":"content_block_delta","index":2,"delta":{"type":"input_json_delta","partial_json":"lo\"}"}}"#,
            #"{"type":"content_block_stop","index":2}"#,
            #"{"type":"message_delta","delta":{"stop_reason":"tool_use"},"usage":{"output_tokens":30}}"#,
            #"{"type":"message_stop"}"#,
        ]
        let transport = MockTransport(sse: sse(events, event: "message"))
        let provider = AnthropicProvider(profile: profile(.anthropic), credentials: creds, transport: transport)
        let completion = try await provider.complete(LLMRequest(systemPrompt: "", messages: [.user("weather")], tools: [weatherTool]))
        #expect(completion.text == "Checking.")
        #expect(completion.reasoning == "Need weather.")
        #expect(completion.toolCalls == [ToolCall(id: "toolu_1", name: "get_weather", rawArguments: #"{"city": "Oslo"}"#)])
        #expect(completion.usage == TokenUsage(inputTokens: 20, outputTokens: 30))
        #expect(completion.stopReason == .toolUse)
        let payload = try #require(completion.nativeContent?.payload.arrayValue)
        #expect(payload[0]["signature"] == "sig123")
        #expect(payload[2]["input"] == ["city": "Oslo"])

        // Echo: the next request sends the native blocks verbatim.
        let assistant = LLMMessage.assistant(completion.text, toolCalls: completion.toolCalls, nativeContent: completion.nativeContent)
        let encoded = AnthropicProvider.encodeMessages([.user("weather"), assistant])
        #expect(encoded[1]["content"]?[0]?["type"] == "thinking")

        let sent = try #require(transport.requests.first)
        #expect(sent.url?.absoluteString == "https://api.anthropic.com/v1/messages")
        #expect(sent.value(forHTTPHeaderField: "x-api-key") == "sk-test")
        #expect(sent.value(forHTTPHeaderField: "anthropic-version") == AnthropicProvider.apiVersion)
        #expect(sent.value(forHTTPHeaderField: "Authorization") == nil)
    }

    @Test func streamErrorEventThrows() async {
        let provider = AnthropicProvider(profile: profile(.anthropic), credentials: creds, transport: MockTransport(sse: sse([#"{"type":"error","error":{"type":"overloaded_error","message":"Overloaded"}}"#])))
        await #expect(throws: ProviderError.provider("Overloaded")) {
            _ = try await provider.complete(LLMRequest(systemPrompt: "", messages: [.user("q")]))
        }
    }
}

@Suite struct GeminiProviderTests {
    @Test func endpointKeepsColonAndUsesHeaderKey() async throws {
        let chunk = #"{"candidates":[{"content":{"role":"model","parts":[{"text":"Hello"}]},"finishReason":"STOP"}],"usageMetadata":{"promptTokenCount":4,"candidatesTokenCount":2}}"#
        let transport = MockTransport(sse: sse([chunk]))
        var p = profile(.gemini)
        p.modelID = "models/gemini-test"
        let provider = GeminiProvider(profile: p, credentials: creds, transport: transport)
        let completion = try await provider.complete(LLMRequest(systemPrompt: "sys", messages: [.user("hi")]))
        #expect(completion.text == "Hello")
        #expect(completion.stopReason == .endTurn)
        let sent = try #require(transport.requests.first)
        #expect(sent.url?.absoluteString == "https://generativelanguage.googleapis.com/v1beta/models/gemini-test:streamGenerateContent?alt=sse")
        #expect(sent.value(forHTTPHeaderField: "x-goog-api-key") == "sk-test")
        #expect(transport.lastBody?["systemInstruction"]?["parts"]?[0]?["text"] == "sys")
    }

    @Test func schemaIsSanitized() {
        let schema: JSONValue = [
            "type": "object",
            "$schema": "x",
            "additionalProperties": false,
            "properties": ["when": ["type": ["string", "null"], "format": "date-time", "pattern": "x"]],
        ]
        let clean = GeminiProvider.sanitizeSchema(schema)
        #expect(clean["additionalProperties"] == nil)
        #expect(clean["$schema"] == nil)
        #expect(clean["properties"]?["when"]?["type"] == "string")
        #expect(clean["properties"]?["when"]?["nullable"] == true)
        #expect(clean["properties"]?["when"]?["pattern"] == nil)
    }

    @Test func functionCallsAndThoughtSignaturesRoundTrip() async throws {
        let chunk = #"{"candidates":[{"content":{"role":"model","parts":[{"functionCall":{"name":"get_weather","args":{"city":"Rome"}},"thoughtSignature":"abc"}]},"finishReason":"STOP"}]}"#
        let provider = GeminiProvider(profile: profile(.gemini), credentials: creds, transport: MockTransport(sse: sse([chunk])))
        let completion = try await provider.complete(LLMRequest(systemPrompt: "", messages: [.user("w")], tools: [weatherTool]))
        #expect(completion.stopReason == .toolUse)
        let call = try #require(completion.toolCalls.first)
        #expect(call.arguments == ["city": "Rome"])

        let assistant = LLMMessage.assistant("", toolCalls: [call], nativeContent: completion.nativeContent)
        let result = LLMMessage.toolResult(ToolResultContent(toolCallID: call.id, toolName: "get_weather", content: #"{"temp":30}"#, isError: false))
        let contents = GeminiProvider.encodeContents([.user("w"), assistant, result])
        #expect(contents[1]["role"] == "model")
        #expect(contents[1]["parts"]?[0]?["thoughtSignature"] == "abc")
        #expect(contents[2]["parts"]?[0]?["functionResponse"]?["name"] == "get_weather")
        #expect(contents[2]["parts"]?[0]?["functionResponse"]?["response"]?["temp"] == 30)
    }

    @Test func blockedPromptThrows() async {
        let provider = GeminiProvider(profile: profile(.gemini), credentials: creds, transport: MockTransport(sse: sse([#"{"promptFeedback":{"blockReason":"SAFETY"}}"#])))
        await #expect(throws: ProviderError.self) {
            _ = try await provider.complete(LLMRequest(systemPrompt: "", messages: [.user("q")]))
        }
    }

    @Test func modelDiscoveryFiltersGenerateContent() async throws {
        let json = #"{"models":[{"name":"models/chat-a","displayName":"Chat A","supportedGenerationMethods":["generateContent"]},{"name":"models/embed-b","supportedGenerationMethods":["embedContent"]}]}"#
        let provider = GeminiProvider(profile: profile(.gemini), credentials: creds, transport: MockTransport(json: json))
        let models = try await provider.listModels()
        #expect(models == [ModelInfo(id: "chat-a", displayName: "Chat A")])
    }
}

@Suite struct ProviderProfileTests {
    @Test func baseURLRules() throws {
        var p = ProviderProfile(name: "x", kind: .customOpenAICompatible, baseURL: "https://gateway.example.com/v1/", modelID: "m")
        #expect(try p.normalizedBaseURL().absoluteString == "https://gateway.example.com/v1")
        p.baseURL = "http://gateway.example.com/v1"
        #expect(throws: ProviderError.self) { try p.normalizedBaseURL() }
        p.baseURL = "http://192.168.0.10:11434/v1"
        #expect(try p.normalizedBaseURL().host == "192.168.0.10")
        p.baseURL = "http://mac-studio.local:11434/v1"
        #expect(throws: Never.self) { try p.normalizedBaseURL() }
        p.baseURL = "https://user:pass@example.com"
        #expect(throws: ProviderError.self) { try p.normalizedBaseURL() }
        p.baseURL = "ftp://example.com"
        #expect(throws: ProviderError.self) { try p.normalizedBaseURL() }
    }

    @Test func headerValidation() {
        #expect(HTTPHeaderEntry(name: "X-Org", value: "1").validationError == nil)
        #expect(HTTPHeaderEntry(name: "Authorization", value: "x").validationError != nil)
        #expect(HTTPHeaderEntry(name: "Bad Header", value: "x").validationError != nil)
        #expect(HTTPHeaderEntry(name: "X-Inject", value: "a\r\nb").validationError != nil)
    }

    @Test func validationListsMissingPieces() {
        let p = ProviderProfile(name: "OpenAI", kind: .openAI)
        let errors = p.validationErrors(hasAPIKey: false)
        #expect(errors.contains("Add an API key."))
        #expect(errors.contains { $0.contains("model ID") })
        #expect(ProviderProfile(name: "Local", kind: .ollama, modelID: "m").validationErrors(hasAPIKey: false).isEmpty)
    }

    @Test func noProviderShipsADefaultModel() {
        for kind in ProviderKind.allCases {
            #expect(ProviderProfile(name: "x", kind: kind).modelID.isEmpty)
        }
    }

    @Test func factoryPicksProtocol() {
        #expect(ProviderFactory.make(profile: profile(.anthropic), credentials: creds) is AnthropicProvider)
        #expect(ProviderFactory.make(profile: profile(.gemini), credentials: creds) is GeminiProvider)
        #expect(ProviderFactory.make(profile: profile(.openRouter), credentials: creds) is OpenAIChatProvider)
    }
}
