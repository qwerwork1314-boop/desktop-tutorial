import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif
import Testing
@testable import OmniKit

@Suite struct MiniMaxSpeechTests {
    @Test func nativeRequestAndHexAudio() async throws {
        let result = try await MiniMaxSpeechClient.synthesize(
            "你好", voiceID: "clone-voice", credentials: .init(apiKey: "test"), timeout: 20,
            baseURL: "https://api.minimax.cn/v1"
        ) { request in
            #expect(request.url?.absoluteString == "https://api.minimax.cn/v1/t2a_v2")
            #expect(request.value(forHTTPHeaderField: "Authorization") == "Bearer test")
            let body = try JSONValue.parse(data: #require(request.httpBody))
            #expect(body["model"] == "speech-2.8-hd")
            #expect(body["text"] == "你好")
            #expect(body["voice_setting"]?["voice_id"] == "clone-voice")
            #expect(body["output_format"] == "hex")
            let response = HTTPURLResponse(url: try #require(request.url), statusCode: 200, httpVersion: nil, headerFields: nil)!
            return (Data(#"{"base_resp":{"status_code":0},"data":{"audio":"494433ff"}}"#.utf8), response)
        }
        #expect(result == Data([0x49, 0x44, 0x33, 0xff]))
    }

    @Test func rejectsOtherHostsWithoutSendingKey() async {
        await #expect(throws: ProviderError.invalidBaseURL("https://example.test/v1")) {
            _ = try await MiniMaxSpeechClient.synthesize(
                "hello", voiceID: "voice", credentials: .init(apiKey: "test"), timeout: 30,
                baseURL: "https://example.test/v1"
            ) { _ in
                Issue.record("Should not send the key to another host.")
                throw ProviderError.missingAPIKey
            }
        }
    }

    @Test func rejectsVendorFailureInsideHTTP200() async {
        await #expect(throws: ProviderError.decoding("MiniMax speech status 1004.")) {
            _ = try await MiniMaxSpeechClient.synthesize("hello", voiceID: "voice", credentials: .init(apiKey: "test"), timeout: 30) { request in
                (Data(#"{"base_resp":{"status_code":1004}}"#.utf8),
                 HTTPURLResponse(url: try #require(request.url), statusCode: 200, httpVersion: nil, headerFields: nil)!)
            }
        }
    }
}
