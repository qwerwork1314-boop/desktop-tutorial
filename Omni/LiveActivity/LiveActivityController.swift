import ActivityKit
import Foundation
import OSLog

/// Owns the Omni Live Activity (Dynamic Island + Lock Screen) for a session.
///
/// Updates are coalesced: phase changes are sent immediately, while level /
/// transcript refreshes are throttled to one update per `minimumInterval` so
/// the activity stays within the system's update budget and battery costs.
@MainActor
final class LiveActivityController {
    struct Preferences: Sendable {
        var theme: OmniTheme = .aurora
        var showTranscript = true
        var showModelName = true
    }

    private let logger = Logger(subsystem: "Omni", category: "LiveActivity")
    private var activity: Activity<OmniActivityAttributes>?
    private(set) var state = OmniActivityAttributes.ContentState.initial()
    private var lastSent: Date = .distantPast
    private var throttledTask: Task<Void, Never>?
    private let minimumInterval: TimeInterval = 1.0

    var isRunning: Bool { activity != nil }

    var areActivitiesEnabled: Bool {
        ActivityAuthorizationInfo().areActivitiesEnabled
    }

    /// Starts a new activity, ending any stale Omni activities first.
    /// Returns false if Live Activities are disabled or the request failed.
    @discardableResult
    func start(sessionID: String, modelName: String, micActive: Bool, preferences: Preferences) async -> Bool {
        await endAll(immediately: true)
        guard areActivitiesEnabled else {
            logger.info("Live Activities are disabled by the user")
            return false
        }
        let attributes = OmniActivityAttributes(
            sessionID: sessionID,
            modelName: modelName,
            startedAt: .now,
            themeRaw: preferences.theme.rawValue,
            showTranscript: preferences.showTranscript,
            showModelName: preferences.showModelName
        )
        state = .initial(micActive: micActive)
        do {
            activity = try Activity.request(
                attributes: attributes,
                content: ActivityContent(state: state, staleDate: Date.now.addingTimeInterval(15 * 60), relevanceScore: 100),
                pushType: nil
            )
            lastSent = .now
            return true
        } catch {
            logger.error("Live Activity request failed: \(error.localizedDescription, privacy: .public)")
            activity = nil
            return false
        }
    }

    /// Mutates the content state. Phase changes are delivered immediately;
    /// other changes are coalesced.
    func update(_ mutate: (inout OmniActivityAttributes.ContentState) -> Void) {
        let previousPhase = state.phase
        mutate(&state)
        guard activity != nil else { return }
        if state.phase != previousPhase || Date.now.timeIntervalSince(lastSent) >= minimumInterval {
            sendNow()
        } else if throttledTask == nil {
            let delay = max(0.05, minimumInterval - Date.now.timeIntervalSince(lastSent))
            throttledTask = Task { [weak self] in
                try? await Task.sleep(for: .seconds(delay))
                guard let self, !Task.isCancelled else { return }
                self.throttledTask = nil
                self.sendNow()
            }
        }
    }

    private func sendNow() {
        throttledTask?.cancel()
        throttledTask = nil
        guard let activity else { return }
        lastSent = .now
        let content = ActivityContent(state: state, staleDate: Date.now.addingTimeInterval(15 * 60), relevanceScore: 100)
        Task {
            await activity.update(content)
        }
    }

    /// Ends the current activity with a final state that stays visible for
    /// `lingerSeconds`, then the system dismisses it.
    func finish(phase: AssistantPhase, detail: String, lingerSeconds: TimeInterval = 4) async {
        throttledTask?.cancel()
        throttledTask = nil
        guard let activity else { return }
        state.phase = phase
        state.detail = detail
        state.micActive = false
        state.toolName = nil
        let content = ActivityContent(state: state, staleDate: nil)
        await activity.end(content, dismissalPolicy: .after(Date.now.addingTimeInterval(lingerSeconds)))
        self.activity = nil
    }

    /// A preview expiry must never stop a newer, real voice activity.
    func endPreview(sessionID: String) async {
        guard let preview = activity, preview.attributes.sessionID == sessionID else { return }
        throttledTask?.cancel()
        throttledTask = nil
        activity = nil
        var final = state
        final.phase = .completed
        await preview.end(ActivityContent(state: final, staleDate: nil), dismissalPolicy: .immediate)
    }

    /// Ends every Omni activity, including ones left over from a previous process.
    func endAll(immediately: Bool) async {
        throttledTask?.cancel()
        throttledTask = nil
        for running in Activity<OmniActivityAttributes>.activities {
            var final = running.content.state
            final.micActive = false
            if !final.phase.isTerminal { final.phase = .cancelled }
            await running.end(
                ActivityContent(state: final, staleDate: nil),
                dismissalPolicy: immediately ? .immediate : .after(Date.now.addingTimeInterval(3))
            )
        }
        activity = nil
    }
}
