#if OMNI_SIDE_BUTTON
import AppIntents

/// Optional: launches Omni from the iPhone side button (press and hold).
///
/// Only compiled into the `SideButton` build configuration, which carries the
/// restricted `com.apple.developer.side-button-access.allow` entitlement.
/// Apple documents this as available on iPhone in Japan only (iOS 26.2+, Apple
/// Account region Japan, device physically in Japan).
@available(iOS 26.2, *)
@AppIntent(schema: .assistant.activate)
struct OmniSideButtonIntent {
    static let supportedModes: IntentModes = .foreground

    @MainActor
    func perform() async throws -> some IntentResult {
        await AssistantCoordinator.shared.activateVoiceSession(source: .sideButton)
        return .result()
    }
}
#endif
