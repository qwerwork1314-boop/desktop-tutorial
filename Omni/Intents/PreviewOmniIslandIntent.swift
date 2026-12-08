import AppIntents

/// Assign this shortcut to the Action Button to check the system entry point
/// before setting up a model or granting microphone access.
struct PreviewOmniIslandIntent: AppIntent {
    static let title: LocalizedStringResource = "Preview Omni"
    static let description = IntentDescription("Tests the Dynamic Island without a model or microphone.")
    static let supportedModes: IntentModes = .foreground(.immediate)

    @MainActor
    func perform() async throws -> some IntentResult & ProvidesDialog {
        if await AssistantCoordinator.shared.previewDynamicIsland() {
            return .result(dialog: "Preview started. Check the Dynamic Island.")
        }
        return .result(dialog: "Preview could not start. Check Live Activities or stop the current Omni session.")
    }
}
