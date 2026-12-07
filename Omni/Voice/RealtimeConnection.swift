import Foundation
import OmniKit
import OSLog

/// WebSocket client for speech-to-speech sessions that use the OpenAI
/// Realtime protocol (OpenAI, or gateways that implement it).
final class RealtimeConnection: NSObject, @unchecked Sendable, URLSessionWebSocketDelegate {
    private let logger = Logger(subsystem: "Omni", category: "Realtime")
    private var session: URLSession?
    private var socket: URLSessionWebSocketTask?
    private var continuation: AsyncStream<RealtimeServerEvent>.Continuation?
    private let sendQueue = DispatchQueue(label: "omni.realtime.send")
    private let lock = NSLock()

    private var currentSocket: URLSessionWebSocketTask? {
        lock.withLock { socket }
    }

    /// Connects and returns the stream of server events. The stream ends when
    /// the socket closes.
    func connect(profile: ProviderProfile, credentials: ProviderCredentials) throws -> AsyncStream<RealtimeServerEvent> {
        close()
        var request = URLRequest(url: try profile.realtimeURL())
        request.timeoutInterval = profile.timeoutSeconds
        if let key = credentials.apiKey, !key.isEmpty {
            request.setValue("Bearer \(key)", forHTTPHeaderField: "Authorization")
        } else if profile.kind.requiresAPIKey {
            throw ProviderError.missingAPIKey
        }
        if profile.realtimeProtocol == .beta {
            request.setValue("realtime=v1", forHTTPHeaderField: "OpenAI-Beta")
        }
        for header in profile.headers where header.validationError == nil {
            let value = header.isSecret ? (credentials.secretHeaderValues[header.name] ?? "") : header.value
            if !value.isEmpty { request.setValue(value, forHTTPHeaderField: header.name) }
        }
        let configuration = URLSessionConfiguration.default
        configuration.waitsForConnectivity = false
        let session = URLSession(configuration: configuration, delegate: self, delegateQueue: nil)
        let socket = session.webSocketTask(with: request)
        socket.maximumMessageSize = 16 * 1024 * 1024
        self.session = session
        lock.withLock { self.socket = socket }

        let (stream, continuation) = AsyncStream<RealtimeServerEvent>.makeStream(bufferingPolicy: .unbounded)
        self.continuation = continuation
        socket.resume()
        receive(on: socket)
        return stream
    }

    private func receive(on socket: URLSessionWebSocketTask) {
        socket.receive { [weak self] result in
            guard let self, self.currentSocket === socket else { return }
            switch result {
            case .success(let message):
                switch message {
                case .string(let text):
                    self.continuation?.yield(RealtimeServerEvent.parse(text))
                case .data(let data):
                    self.continuation?.yield(RealtimeServerEvent.parse(String(decoding: data, as: UTF8.self)))
                @unknown default:
                    break
                }
                self.receive(on: socket)
            case .failure(let error):
                self.logger.info("Realtime socket closed: \(error.localizedDescription, privacy: .public)")
                self.continuation?.yield(.error(error.localizedDescription))
                self.continuation?.finish()
            }
        }
    }

    /// Thread-safe; may be called from the audio thread.
    func send(_ event: JSONValue) {
        guard let socket = currentSocket else { return }
        let text = event.serialized()
        sendQueue.async {
            socket.send(.string(text)) { [weak self] error in
                if let error { self?.logger.debug("Send failed: \(error.localizedDescription, privacy: .public)") }
            }
        }
    }

    func close() {
        let socket: URLSessionWebSocketTask? = lock.withLock {
            defer { self.socket = nil }
            return self.socket
        }
        socket?.cancel(with: .normalClosure, reason: nil)
        session?.invalidateAndCancel()
        session = nil
        continuation?.finish()
        continuation = nil
    }

    func urlSession(_ session: URLSession, webSocketTask: URLSessionWebSocketTask, didCloseWith closeCode: URLSessionWebSocketTask.CloseCode, reason: Data?) {
        let detail = reason.map { String(decoding: $0, as: UTF8.self) } ?? ""
        if closeCode != .normalClosure {
            continuation?.yield(.error("Connection closed (\(closeCode.rawValue)) \(detail)"))
        }
        continuation?.finish()
    }
}
