import SwiftUI
import UIKit

struct ActiveTransfer: Identifiable, Equatable {
    let id: UUID
    var name: String
    var receivedBytes: Int64
    var totalBytes: Int64?
    let startedAt: Date

    var fraction: Double? {
        guard let total = totalBytes, total > 0 else { return nil }
        return min(1, Double(receivedBytes) / Double(total))
    }

    var bytesPerSecond: Double {
        let elapsed = Date().timeIntervalSince(startedAt)
        return elapsed > 0.3 ? Double(receivedBytes) / elapsed : 0
    }
}

/// Owns the HTTP server's lifecycle and publishes its state to the UI (main thread).
final class ServerManager: ObservableObject {
    enum Status: Equatable {
        case stopped
        case starting
        case running(port: UInt16)
        case failed(message: String)
    }

    @Published private(set) var status: Status = .stopped
    @Published private(set) var wantsRunning = false
    @Published private(set) var transfers: [ActiveTransfer] = []
    @Published private(set) var localNetworkDenied = false

    static let preferredPort: UInt16 = 8080

    private let fileStore: FileStore
    private var server: HTTPServer?
    private var restartAttempts = 0
    private let localNetworkProbe = LocalNetworkProbe()
    private var backgroundTask: UIBackgroundTaskIdentifier = .invalid
    private let feedback = UINotificationFeedbackGenerator()

    init(fileStore: FileStore) {
        self.fileStore = fileStore
        localNetworkProbe.onStatusChange = { [weak self] denied in
            self?.localNetworkDenied = denied
        }
    }

    var isRunning: Bool {
        if case .running = status { return true }
        return false
    }

    var port: UInt16? {
        if case .running(let port) = status { return port }
        return nil
    }

    func toggle() {
        if wantsRunning {
            stop()
        } else {
            start()
        }
    }

    func start() {
        wantsRunning = true
        restartAttempts = 0
        launchServer()
        localNetworkProbe.start()
    }

    func stop() {
        wantsRunning = false
        shutdownServer()
        status = .stopped
        transfers.removeAll()
        localNetworkProbe.stop()
        UIApplication.shared.isIdleTimerDisabled = false
        endBackgroundTask()
    }

    func handleScenePhase(_ phase: ScenePhase) {
        switch phase {
        case .active:
            endBackgroundTask()
            if wantsRunning && server == nil {
                restartAttempts = 0
                launchServer()
            }
        case .background:
            if !transfers.isEmpty {
                beginBackgroundTask()
            }
        default:
            break
        }
    }

    // MARK: - Server lifecycle

    private func launchServer() {
        shutdownServer()
        status = .starting
        UIApplication.shared.isIdleTimerDisabled = true

        let fileManager = FileManager.default
        let incoming = fileManager.temporaryDirectory.appendingPathComponent("Incoming", isDirectory: true)
        try? fileManager.removeItem(at: incoming) // leftovers from interrupted uploads
        try? fileManager.createDirectory(at: incoming, withIntermediateDirectories: true)

        let context = ServerContext(
            documentsDirectory: fileStore.documentsURL,
            incomingDirectory: incoming,
            deviceName: UIDevice.current.name,
            webPage: WebPage.data,
            onProgress: { [weak self] id, name, received, total in
                DispatchQueue.main.async {
                    self?.updateTransfer(id: id, name: name, received: received, total: total)
                }
            },
            onFinished: { [weak self] id, savedFiles in
                DispatchQueue.main.async {
                    self?.finishTransfer(id: id, savedFiles: savedFiles)
                }
            }
        )

        let newServer = HTTPServer(context: context)
        newServer.onEvent = { [weak self, weak newServer] event in
            DispatchQueue.main.async {
                guard let manager = self, let current = newServer, manager.server === current else { return }
                manager.handle(event)
            }
        }
        server = newServer
        newServer.start(preferredPort: ServerManager.preferredPort)
    }

    private func shutdownServer() {
        server?.stop()
        server = nil
    }

    private func handle(_ event: HTTPServer.Event) {
        switch event {
        case .ready(let port):
            restartAttempts = 0
            status = .running(port: port)
        case .failed(let message):
            shutdownServer()
            let inForeground = UIApplication.shared.applicationState != .background
            if wantsRunning && inForeground && restartAttempts < 3 {
                // The listener can be torn down by iOS (e.g. after suspension); try again.
                restartAttempts += 1
                status = .starting
                DispatchQueue.main.asyncAfter(deadline: .now() + 1) { [weak self] in
                    guard let self = self, self.wantsRunning, self.server == nil else { return }
                    self.launchServer()
                }
            } else {
                status = .failed(message: message)
                transfers.removeAll()
                if inForeground {
                    // Give up; the user can tap Start again.
                    wantsRunning = false
                    UIApplication.shared.isIdleTimerDisabled = false
                    localNetworkProbe.stop()
                }
                // In the background, wantsRunning stays true so the server restarts on return.
            }
        }
    }

    // MARK: - Transfers

    private func updateTransfer(id: UUID, name: String, received: Int64, total: Int64?) {
        guard server != nil else { return }
        if let index = transfers.firstIndex(where: { $0.id == id }) {
            transfers[index].receivedBytes = received
            transfers[index].totalBytes = total
            if !name.isEmpty {
                transfers[index].name = name
            }
        } else {
            transfers.append(ActiveTransfer(id: id,
                                            name: name,
                                            receivedBytes: received,
                                            totalBytes: total,
                                            startedAt: Date()))
        }
    }

    private func finishTransfer(id: UUID, savedFiles: [URL]) {
        transfers.removeAll { $0.id == id }
        if !savedFiles.isEmpty {
            fileStore.reload()
            feedback.notificationOccurred(.success)
        }
        if transfers.isEmpty {
            endBackgroundTask()
        }
    }

    // MARK: - Background time

    private func beginBackgroundTask() {
        guard backgroundTask == .invalid else { return }
        backgroundTask = UIApplication.shared.beginBackgroundTask(withName: "FinishUploads") { [weak self] in
            self?.endBackgroundTask()
        }
    }

    private func endBackgroundTask() {
        guard backgroundTask != .invalid else { return }
        UIApplication.shared.endBackgroundTask(backgroundTask)
        backgroundTask = .invalid
    }
}
