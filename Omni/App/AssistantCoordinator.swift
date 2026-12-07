import Foundation
import Observation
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

/// Phase 1 coordinator: hardware-button activation and the Dynamic Island.
@MainActor
@Observable
final class AssistantCoordinator {
    static let shared = AssistantCoordinator()

    enum Presentation: Equatable {
        case voice
        case text
    }

    var presentation: Presentation?
    private(set) var phase: AssistantPhase = .completed
    let liveActivity = LiveActivityController()

    private init() {}

    func activateVoiceSession(source: ActivationSource) async {
        UIImpactFeedbackGenerator(style: .medium).impactOccurred()
        presentation = .voice
        phase = .starting
        await liveActivity.start(
            sessionID: UUID().uuidString,
            modelName: "Omni",
            micActive: false,
            preferences: .init()
        )
        phase = .listening
        liveActivity.update { $0.phase = .listening; $0.micActive = true }
    }

    func presentTextSession() {
        presentation = .text
    }

    func stopEverything(reason: StopReason) async {
        phase = .cancelled
        await liveActivity.endAll(immediately: false)
    }

    func handle(url: URL) {
        guard url.scheme == "omni" else { return }
        if url.host == "voice" { presentation = .voice }
    }
}
