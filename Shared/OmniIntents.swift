import AppIntents
import Foundation

// These intents are compiled into BOTH the app and the widget extension:
// - Controls and Live Activity buttons reference intent types from the widget
//   extension, so the types must exist there.
// - The system runs `perform()` in the app process (foreground intents and
//   `LiveActivityIntent`s), so the real work is compiled only into the app.
//   The widget extension builds with `WIDGET_EXTENSION` and gets no-op bodies.

/// Primary hardware-button entry point. Assign the "Start Omni" App Shortcut
/// (or the Omni control) to the Action Button.
///
/// `supportedModes = .foreground(.immediate)`: iOS brings Omni to the foreground
/// before `perform()` runs. That is required because iOS does not let an app
/// start microphone capture from the background.
struct StartOmniAssistantIntent: AppIntent {
    static let title: LocalizedStringResource = "Start Omni"
    static let description = IntentDescription(
        "Starts a hands-free voice session with Omni and shows it in the Dynamic Island."
    )
    static let supportedModes: IntentModes = .foreground(.immediate)

    init() {}

    @MainActor
    func perform() async throws -> some IntentResult {
        #if !WIDGET_EXTENSION
        await AssistantCoordinator.shared.activateVoiceSession(source: .appShortcut)
        #endif
        return .result()
    }
}

/// Stops the running session from the Dynamic Island, the Lock Screen, Siri,
/// Shortcuts or a control. Runs in the background without opening the app.
struct StopOmniSessionIntent: LiveActivityIntent {
    static let title: LocalizedStringResource = "Stop Omni"
    static let description = IntentDescription(
        "Stops the current Omni session, turns off the microphone and dismisses the Live Activity."
    )
    static let supportedModes: IntentModes = .background

    init() {}

    @MainActor
    func perform() async throws -> some IntentResult {
        #if !WIDGET_EXTENSION
        await AssistantCoordinator.shared.stopEverything(reason: .userStopped)
        #endif
        return .result()
    }
}

/// How Omni should open when launched from a control or Spotlight.
enum OmniLaunchMode: String, AppEnum {
    case voice
    case text

    static let typeDisplayRepresentation: TypeDisplayRepresentation = "Omni Mode"
    static let caseDisplayRepresentations: [OmniLaunchMode: DisplayRepresentation] = [
        .voice: DisplayRepresentation(title: "Voice", image: .init(systemName: "waveform")),
        .text: DisplayRepresentation(title: "Text", image: .init(systemName: "keyboard")),
    ]
}

/// Opens Omni directly into a voice or text session. Used by the Control
/// Center / Lock Screen / Action Button control (controls that launch an app
/// must use an `OpenIntent`).
struct OpenOmniIntent: OpenIntent {
    static let title: LocalizedStringResource = "Open Omni"
    static let description = IntentDescription("Opens Omni in voice or text mode.")

    @Parameter(title: "Mode", default: .voice)
    var target: OmniLaunchMode

    init() {}

    init(mode: OmniLaunchMode) {
        self.target = mode
    }

    @MainActor
    func perform() async throws -> some IntentResult {
        #if !WIDGET_EXTENSION
        switch target {
        case .voice:
            await AssistantCoordinator.shared.activateVoiceSession(source: .control)
        case .text:
            AssistantCoordinator.shared.presentTextSession()
        }
        #endif
        return .result()
    }
}
