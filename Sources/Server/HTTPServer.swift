import Foundation
import Network

/// A minimal HTTP/1.1 server built on `NWListener` (Network.framework). No third-party code.
final class HTTPServer {
    enum Event {
        case ready(port: UInt16)
        case failed(message: String)
    }

    /// Called on the server's private queue.
    var onEvent: ((Event) -> Void)?

    private let context: ServerContext
    private let queue = DispatchQueue(label: "com.personal.lanfiletransfer.listener")
    private var listener: NWListener?
    private var connections: [ObjectIdentifier: HTTPConnection] = [:]
    private var isStopped = false

    private static let maxConnections = 64
    private static let maxPortAttempts = 10

    init(context: ServerContext) {
        self.context = context
    }

    /// Starts listening on `preferredPort`, moving to the next port if it is in use.
    func start(preferredPort: UInt16) {
        queue.async {
            self.startListener(port: preferredPort, attemptsLeft: HTTPServer.maxPortAttempts)
        }
    }

    func stop() {
        queue.async {
            self.isStopped = true
            self.listener?.stateUpdateHandler = nil
            self.listener?.newConnectionHandler = nil
            self.listener?.cancel()
            self.listener = nil
            let active = Array(self.connections.values)
            self.connections.removeAll()
            active.forEach { $0.cancel() }
        }
    }

    private func startListener(port: UInt16, attemptsLeft: Int) {
        guard !isStopped else { return }

        let parameters = NWParameters.tcp
        parameters.allowLocalEndpointReuse = true
        parameters.includePeerToPeer = false

        guard let endpointPort = NWEndpoint.Port(rawValue: port) else {
            onEvent?(.failed(message: "Invalid port \(port)"))
            return
        }

        let newListener: NWListener
        do {
            newListener = try NWListener(using: parameters, on: endpointPort)
        } catch {
            retryOrFail(error: error, port: port, attemptsLeft: attemptsLeft)
            return
        }

        newListener.stateUpdateHandler = { [weak self, weak newListener] state in
            guard let self = self, let newListener = newListener, self.listener === newListener else { return }
            switch state {
            case .ready:
                self.onEvent?(.ready(port: newListener.port?.rawValue ?? port))
            case .failed(let error):
                newListener.cancel()
                self.listener = nil
                self.retryOrFail(error: error, port: port, attemptsLeft: attemptsLeft)
            default:
                break
            }
        }
        newListener.newConnectionHandler = { [weak self] connection in
            self?.accept(connection)
        }
        listener = newListener
        newListener.start(queue: queue)
    }

    private func retryOrFail(error: Error, port: UInt16, attemptsLeft: Int) {
        if let networkError = error as? NWError,
           case .posix(let code) = networkError,
           code == .EADDRINUSE,
           attemptsLeft > 1,
           port < UInt16.max {
            startListener(port: port + 1, attemptsLeft: attemptsLeft - 1)
        } else {
            onEvent?(.failed(message: error.localizedDescription))
        }
    }

    private func accept(_ nwConnection: NWConnection) {
        guard !isStopped, connections.count < HTTPServer.maxConnections else {
            nwConnection.cancel()
            return
        }
        let connection = HTTPConnection(connection: nwConnection, context: context)
        let key = ObjectIdentifier(connection)
        connection.onClose = { [weak self] in
            self?.queue.async {
                self?.connections.removeValue(forKey: key)
            }
        }
        connections[key] = connection
        connection.start()
    }
}
