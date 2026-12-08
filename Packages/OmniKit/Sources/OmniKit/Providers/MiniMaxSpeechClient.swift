import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

public enum MiniMaxSpeechClient {
    private struct Reply: Decodable {
        struct Status: Decodable { let status_code: Int }
        struct Payload: Decodable { let audio: String? }
        let base_resp: Status
        let data: Payload?
    }

    private final class NoRedirects: NSObject, URLSessionTaskDelegate {
        func urlSession(_ session: URLSession, task: URLSessionTask,
                        willPerformHTTPRedirection response: HTTPURLResponse,
                        newRequest request: URLRequest,
                        completionHandler: @escaping @Sendable (URLRequest?) -> Void) {
            completionHandler(nil)
        }
    }

    public static func synthesize(
        _ text: String, voiceID: String, credentials: ProviderCredentials, timeout: Double, baseURL: String = "https://api.minimax.io/v1",
        send: (@Sendable (URLRequest) async throws -> (Data, URLResponse))? = nil
    ) async throws -> Data {
        let voice = voiceID.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !voice.isEmpty, let key = credentials.apiKey?.trimmingCharacters(in: .whitespacesAndNewlines),
              !key.isEmpty else {
            throw ProviderError.unsupported("Set a MiniMax voice ID and API key on the Speech profile.")
        }

        guard let base = URL(string: baseURL), base.scheme == "https",
              let host = base.host, ["api.minimax.io", "api.minimax.cn"].contains(host),
              base.user == nil, base.password == nil, base.query == nil, base.fragment == nil,
              base.port == nil, ["/v1", "/v1/"].contains(base.path) else {
            throw ProviderError.invalidBaseURL(baseURL)
        }
        var r = URLRequest(url: base.appendingPathComponent("t2a_v2"))
        r.httpMethod = "POST"
        r.timeoutInterval = timeout
        r.setValue("Bearer \(key)", forHTTPHeaderField: "Authorization")
        r.setValue("application/json", forHTTPHeaderField: "Content-Type")
        let body: [String: Any] = [
            "model": "speech-2.8-hd", "text": text, "stream": false,
            "output_format": "hex", "voice_setting": ["voice_id": voice],
            "audio_setting": ["format": "mp3"]
        ]
        r.httpBody = try JSONSerialization.data(withJSONObject: body)

        let (data, response): (Data, URLResponse)
        if let send {
            (data, response) = try await send(r)
        } else {
            let session = URLSession(configuration: .ephemeral, delegate: NoRedirects(), delegateQueue: nil)
            defer { session.finishTasksAndInvalidate() }
            (data, response) = try await session.data(for: r)
        }
        try Task.checkCancellation()
        guard let http = response as? HTTPURLResponse else {
            throw ProviderError.decoding("Missing MiniMax HTTP response.")
        }
        guard (200..<300).contains(http.statusCode) else {
            throw ProviderError.http(status: http.statusCode, message: "MiniMax speech request failed.")
        }
        let reply = try JSONDecoder().decode(Reply.self, from: data)
        guard reply.base_resp.status_code == 0 else {
            throw ProviderError.decoding("MiniMax speech status \(reply.base_resp.status_code).")
        }
        guard let hex = reply.data?.audio, !hex.isEmpty, hex.utf8.count.isMultiple(of: 2) else {
            throw ProviderError.decoding("Missing or invalid MiniMax audio hex.")
        }

        var mp3 = Data()
        mp3.reserveCapacity(hex.utf8.count / 2)
        var high: UInt8?
        for byte in hex.utf8 {
            let n: UInt8
            switch byte {
            case 48...57: n = byte - 48
            case 65...70: n = byte - 55
            case 97...102: n = byte - 87
            default: throw ProviderError.decoding("Invalid MiniMax audio hex.")
            }
            if let h = high { mp3.append((h << 4) | n); high = nil }
            else { high = n }
        }
        return mp3
    }
}
