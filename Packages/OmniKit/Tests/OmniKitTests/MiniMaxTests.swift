import Foundation
import Testing
@testable import OmniKit

@Suite struct MiniMaxTests {
    private let profile = ProviderProfile(name: "MiniMax", kind: .miniMax, modelID: "MiniMax-M3.1-Flash")
    private let key = ProviderCredentials(apiKey: "  sk-test  ")

    @Test func presetAndAuthenticatedCompletion() async throws {
        let transport = MockTransport(json: #"{"choices":[{"message":{"content":"你好","reasoning_content":"internal"},"finish_reason":"stop"}]}"#)
        let provider = OpenAIChatProvider(profile: profile, credentials: key, transport: transport)
        let response = try await provider.complete(LLMRequest(systemPrompt: "", messages: [.user("hi")], stream: false))
        let request = try #require(transport.requests.first)
        #expect(request.url?.absoluteString == "https://api.minimax.io/v1/chat/completions")
        #expect(request.value(forHTTPHeaderField: "Authorization") == "Bearer sk-test")
        #expect(transport.lastBody?["model"] == "MiniMax-M3.1-Flash")
        #expect(response.text == "你好")
        #expect(response.nativeContent?.payload["reasoning_content"] == "internal")
        #expect(profile.kind.requiresAPIKey)
        #expect(!profile.kind.supportsRealtimeVoice)
        #expect(!profile.kind.supportsSpeechEndpoint)
    }

    @Test func toolHistoryRetainsReasoningOnlyForSameProfile() async throws {
        let transport = MockTransport(sse: sse([
            #"{"choices":[{"delta":{"reasoning_content":"retain "}}]}"#,
            #"{"choices":[{"delta":{"reasoning_content":"exactly","tool_calls":[{"index":0,"id":"t1","function":{"name":"sample","arguments":"{}"}}]},"finish_reason":"tool_calls"}]}"#,
        ], done: true))
        let provider = OpenAIChatProvider(profile: profile, credentials: key, transport: transport)
        let first = try await provider.complete(LLMRequest(systemPrompt: "", messages: [.user("hi")]))
        let followUp = LLMRequest(systemPrompt: "", messages: [
            .assistant(first.text, toolCalls: first.toolCalls, nativeContent: first.nativeContent),
            .toolResult(ToolResultContent(toolCallID: "t1", toolName: "sample", content: "ok", isError: false)),
        ])
        let body = try provider.buildBody(for: followUp)
        #expect(body["messages"]?[0]?["reasoning_content"] == "retain exactly")
        #expect(body["messages"]?[0]?["tool_calls"]?[0]?["id"] == "t1")
        #expect(body["messages"]?[1]?["tool_call_id"] == "t1")
        #expect(body["stream_options"] == nil)
        var changedProfile = profile
        changedProfile.modelID = "MiniMax-M4"
        let changed = OpenAIChatProvider(profile: changedProfile, credentials: key, transport: transport)
        let changedBody = try changed.buildBody(for: followUp)
        #expect(changedBody["messages"]?[0]?["reasoning_content"] == nil)
        let anotherVendor = OpenAIChatProvider(profile: ProviderProfile(name: "OpenAI", kind: .openAI, modelID: "other"), credentials: key, transport: transport)
        let otherBody = try anotherVendor.buildBody(for: followUp)
        #expect(otherBody["messages"]?[0]?["reasoning_content"] == nil)
    }

    @Test func noKeyMakesNoNetworkRequest() async {
        let transport = MockTransport(json: "{}")
        let provider = OpenAIChatProvider(profile: profile, credentials: ProviderCredentials(), transport: transport)
        await #expect(throws: ProviderError.missingAPIKey) {
            _ = try await provider.complete(LLMRequest(systemPrompt: "", messages: [.user("hi")]))
        }
        #expect(transport.requests.isEmpty)
    }
}
