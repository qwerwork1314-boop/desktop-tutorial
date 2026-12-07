import ActivityKit
import Foundation

/// The phases a voice/agent session moves through. Shared by the app (which
/// drives the session) and the widget extension (which renders the Live Activity).
enum AssistantPhase: String, Codable, Hashable, CaseIterable, Sendable {
    case starting
    case listening
    case thinking
    case executingTool
    case awaitingConfirmation
    case speaking
    case completed
    case failed
    case cancelled

    var title: LocalizedStringResource {
        switch self {
        case .starting: "Starting"
        case .listening: "Listening"
        case .thinking: "Thinking"
        case .executingTool: "Working"
        case .awaitingConfirmation: "Needs approval"
        case .speaking: "Speaking"
        case .completed: "Done"
        case .failed: "Something went wrong"
        case .cancelled: "Stopped"
        }
    }

    var symbolName: String {
        switch self {
        case .starting: "sparkle"
        case .listening: "waveform"
        case .thinking: "sparkles"
        case .executingTool: "gearshape.2.fill"
        case .awaitingConfirmation: "hand.raised.fill"
        case .speaking: "speaker.wave.2.fill"
        case .completed: "checkmark.circle.fill"
        case .failed: "exclamationmark.triangle.fill"
        case .cancelled: "stop.circle.fill"
        }
    }

    /// Phases after which the session is over and the activity should be dismissed.
    var isTerminal: Bool {
        switch self {
        case .completed, .failed, .cancelled: true
        default: false
        }
    }

    /// Phases in which the session can still be stopped by the user.
    var isStoppable: Bool { !isTerminal }
}

/// Live Activity model for an Omni session (Dynamic Island + Lock Screen).
///
/// Live Activities are rendered from archived snapshots, so the waveform is a
/// coarse, low-frequency sample (`levels`) refreshed at most about once per
/// second. The real audio-reactive waveform lives in the in-app voice screen.
struct OmniActivityAttributes: ActivityAttributes {
    struct ContentState: Codable, Hashable {
        var phase: AssistantPhase
        /// Short transcript or response summary (already truncated by the app).
        var detail: String
        /// Display name of the tool currently executing, if any.
        var toolName: String?
        /// Whether the microphone is currently capturing.
        var micActive: Bool
        /// Up to 12 normalized (0...1) levels used to draw the waveform glyph.
        var levels: [Double]
        /// Plan progress, when the agent is running a multi-step task.
        var stepIndex: Int
        var stepCount: Int

        static func initial(micActive: Bool = false) -> ContentState {
            ContentState(
                phase: .starting,
                detail: "",
                toolName: nil,
                micActive: micActive,
                levels: Array(repeating: 0.15, count: 12),
                stepIndex: 0,
                stepCount: 0
            )
        }
    }

    var sessionID: String
    /// Name of the model selected for this session, e.g. the configured model ID.
    var modelName: String
    var startedAt: Date
    /// Raw value of `OmniTheme`.
    var themeRaw: String
    var showTranscript: Bool
    var showModelName: Bool

    var theme: OmniTheme { OmniTheme(rawValue: themeRaw) ?? .aurora }
}
