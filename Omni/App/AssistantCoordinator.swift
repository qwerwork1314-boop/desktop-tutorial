import Foundation
import Observation
import OmniKit
import UIKit

enum ActivationSource: String, Codable, Sendable {
    case appShortcut
    case control
    case sideButton
    case liveActivity
    case inApp
    case url
}

enum StopReason: Sendable {
    case userStopped
    case completed
    case timeout
    case failed(String)
}

/// Routes activations (Action Button, controls, Side Button, URLs, the app UI)
/// to voice or text sessions and owns the global stop path.
@MainActor
@Observable
final class AssistantCoordinator {
    static let shared = AssistantCoordinator()

    enum Presentation: String, Identifiable {
        case voice
        case text
        var id: String { rawValue }
    }

    var presentation: Presentation?
    /// A conversation to reopen in the text session.
    var conversationToOpen: UUID?
    let liveActivity = LiveActivityController()
    let voice = VoiceSessionController()
    let text = TextSessionController()

    private var isStartingIslandPreview = false

    private init() {}

    var phase: AssistantPhase {
        if voice.isActive { return voice.phase }
        if text.isRunning { return text.phase }
        return .completed
    }

    /// Hardware-button / control entry point. Pressing again while a session
    /// is listening stops it (press-to-talk, press-to-stop).
    func activateVoiceSession(source: ActivationSource) async {
        guard !isStartingIslandPreview else { return }
        PerformanceMonitor.shared.beginActivation(source: source.rawValue)
        PerformanceMonitor.shared.mark(.intentReceived)
        Haptics.activation()
        if voice.isActive {
            if source == .appShortcut || source == .sideButton || source == .control {
                await voice.stop(reason: .userStopped)
                presentation = nil
            } else {
                presentation = .voice
            }
            return
        }
        text.cancel()
        presentation = .voice
        await voice.start(source: source)
    }

    /// Local smoke test of the widget from the same hardware/Shortcuts path.
    /// No model, microphone, personal data or network is involved.
    func previewDynamicIsland() async -> Bool {
        guard !isStartingIslandPreview, !voice.isActive, !text.isRunning,
              !liveActivity.isRunning else { return false }
        isStartingIslandPreview = true
        defer { isStartingIslandPreview = false }
        let sessionID = UUID().uuidString
        let started = await liveActivity.start(
            sessionID: sessionID,
            modelName: String(localized: "Omni preview"),
            micActive: false,
            preferences: .init(showTranscript: true, showModelName: true)
        )
        guard started else { return false }
        liveActivity.update {
            $0.phase = .thinking
            $0.detail = String(localized: "Local preview · microphone off")
        }
        Task {
            try? await Task.sleep(for: .seconds(20))
            await liveActivity.endPreview(sessionID: sessionID)
        }
        return true
    }

    func presentTextSession(conversation: UUID? = nil) {
        if let conversation { conversationToOpen = conversation }
        presentation = .text
    }

    /// Global cancellation: stops audio, model requests, tool waits and the
    /// Live Activity. Used by the Stop button, the Dynamic Island, controls and Siri.
    func stopEverything(reason: StopReason) async {
        ConfirmationCenter.shared.cancelAll()
        text.cancel()
        await voice.stop(reason: reason)
        await AssistantRuntime.callbackBroker.cancelAll()
        await liveActivity.endAll(immediately: false)
    }

    func dismissSession() async {
        if voice.isActive { await voice.stop(reason: .userStopped) }
        presentation = nil
    }

    func handle(url: URL) {
        guard url.scheme?.lowercased() == "omni" else { return }
        if let callback = XCallbackBridge.parseCallback(url, expectedScheme: "omni") {
            Task { await AssistantRuntime.callbackBroker.deliver(callback) }
            return
        }
        switch url.host?.lowercased() {
        case "voice", "start":
            if !voice.isActive {
                Task { await activateVoiceSession(source: .url) }
            } else {
                presentation = .voice
            }
        case "text":
            presentTextSession()
        case "stop":
            Task { await stopEverything(reason: .userStopped) }
        default:
            break
        }
    }

    /// App returned to the foreground / launched.
    func sceneBecameActive() {
        Haptics.prepare()
        let retention = SettingsStore.shared.settings.privacy.retentionDays
        PersistenceController.shared.applyRetention(days: retention)
        // A Live Activity left over from a previous process with no session behind it.
        if !isStartingIslandPreview && !voice.isActive && !text.isRunning && !liveActivity.isRunning {
            Task { await liveActivity.endAll(immediately: true) }
        }
    }
}
