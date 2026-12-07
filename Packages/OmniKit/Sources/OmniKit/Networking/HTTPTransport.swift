import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

/// Abstraction over HTTP so providers can be unit-tested with canned responses.
public protocol HTTPTransport: Sendable {
    /// Performs a request and returns the full body.
    func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse)
    /// Performs a request and streams the body line by line, preserving empty
    /// lines. Implementations throw `ProviderError.http` for non-2xx responses.
    func lines(for request: URLRequest) async throws -> AsyncThrowingStream<String, Error>
}

public enum ProviderError: Error, Equatable, LocalizedError, Sendable {
    case missingAPIKey
    case invalidBaseURL(String)
    case missingModel
    case http(status: Int, message: String)
    case decoding(String)
    case provider(String)
    case timedOut
    case cancelled
    case spendingLimitReached(String)
    case unsupported(String)

    public var errorDescription: String? {
        switch self {
        case .missingAPIKey: "No API key is configured for this provider."
        case .invalidBaseURL(let url): "The base URL is not valid: \(url)"
        case .missingModel: "No model ID is configured for this provider."
        case .http(let status, let message): "HTTP \(status): \(message)"
        case .decoding(let detail): "Unexpected response: \(detail)"
        case .provider(let message): message
        case .timedOut: "The request timed out."
        case .cancelled: "The request was cancelled."
        case .spendingLimitReached(let detail): "Spending limit reached: \(detail)"
        case .unsupported(let detail): detail
        }
    }

    /// Extracts a human-readable message from common provider error bodies.
    public static func message(fromErrorBody data: Data) -> String {
        if let json = try? JSONValue.parse(data: data) {
            if let message = json["error"]?["message"]?.stringValue { return message }
            if let message = json["error"]?.stringValue { return message }
            if let message = json["message"]?.stringValue { return message }
            if let message = json["detail"]?.stringValue { return message }
        }
        let text = String(decoding: data.prefix(600), as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
        return text.isEmpty ? "No details" : text
    }
}

/// Production transport backed by `URLSession`.
public final class URLSessionTransport: HTTPTransport, @unchecked Sendable {
    private let session: URLSession

    public init(session: URLSession = URLSessionTransport.makeDefaultSession()) {
        self.session = session
    }

    public static func makeDefaultSession() -> URLSession {
        let configuration = URLSessionConfiguration.default
        configuration.timeoutIntervalForRequest = 120
        configuration.timeoutIntervalForResource = 600
        #if canImport(Darwin)
        configuration.waitsForConnectivity = false
        #endif
        configuration.httpMaximumConnectionsPerHost = 4
        configuration.requestCachePolicy = .reloadIgnoringLocalCacheData
        configuration.urlCache = nil
        return URLSession(configuration: configuration)
    }

    public func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        #if canImport(FoundationNetworking)
        let (data, response): (Data, URLResponse) = try await withCheckedThrowingContinuation { continuation in
            let task = session.dataTask(with: request) { data, response, error in
                if let error {
                    continuation.resume(throwing: error)
                } else if let response {
                    continuation.resume(returning: (data ?? Data(), response))
                } else {
                    continuation.resume(throwing: ProviderError.decoding("No response"))
                }
            }
            task.resume()
        }
        #else
        let (data, response) = try await session.data(for: request)
        #endif
        guard let http = response as? HTTPURLResponse else {
            throw ProviderError.decoding("Not an HTTP response")
        }
        return (data, http)
    }

    public func lines(for request: URLRequest) async throws -> AsyncThrowingStream<String, Error> {
        #if canImport(FoundationNetworking)
        // swift-corelibs-foundation has no incremental byte stream; buffer the
        // body (only used by tests and Linux tooling).
        let (data, response) = try await data(for: request)
        guard (200..<300).contains(response.statusCode) else {
            throw ProviderError.http(status: response.statusCode, message: ProviderError.message(fromErrorBody: data))
        }
        var splitter = LineSplitter()
        var all = splitter.append(contentsOf: data)
        if let tail = splitter.finish() { all.append(tail) }
        let lines = all
        return AsyncThrowingStream { continuation in
            for line in lines { continuation.yield(line) }
            continuation.finish()
        }
        #else
        let (bytes, response) = try await session.bytes(for: request)
        guard let http = response as? HTTPURLResponse else {
            throw ProviderError.decoding("Not an HTTP response")
        }
        guard (200..<300).contains(http.statusCode) else {
            var body = Data()
            for try await byte in bytes {
                body.append(byte)
                if body.count > 64 * 1024 { break }
            }
            throw ProviderError.http(status: http.statusCode, message: ProviderError.message(fromErrorBody: body))
        }
        return AsyncThrowingStream { continuation in
            let task = Task {
                var splitter = LineSplitter()
                do {
                    for try await byte in bytes {
                        if let line = splitter.append(byte) { continuation.yield(line) }
                    }
                    if let tail = splitter.finish() { continuation.yield(tail) }
                    continuation.finish()
                } catch {
                    continuation.finish(throwing: error)
                }
            }
            continuation.onTermination = { _ in task.cancel() }
        }
        #endif
    }
}

/// Validates a 2xx status for non-streaming calls.
func ensureSuccess(_ data: Data, _ response: HTTPURLResponse) throws {
    guard (200..<300).contains(response.statusCode) else {
        throw ProviderError.http(status: response.statusCode, message: ProviderError.message(fromErrorBody: data))
    }
}
