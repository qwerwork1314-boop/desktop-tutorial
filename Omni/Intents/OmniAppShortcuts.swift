import AppIntents

/// App Shortcuts appear in Shortcuts, Spotlight and Siri without setup, and can
/// be assigned to the Action Button (Settings › Action Button › Shortcut).
struct OmniAppShortcuts: AppShortcutsProvider {
    static var appShortcuts: [AppShortcut] {
        AppShortcut(
            intent: StartOmniAssistantIntent(),
            phrases: [
                "Start \(.applicationName)",
                "Talk to \(.applicationName)",
            ],
            shortTitle: "Start Omni",
            systemImageName: "waveform.circle.fill"
        )
        AppShortcut(
            intent: PreviewOmniIslandIntent(),
            phrases: ["Preview \(.applicationName)"],
            shortTitle: "Preview Omni",
            systemImageName: "capsule.fill"
        )
        AppShortcut(
            intent: AskOmniIntent(),
            phrases: [
                "Ask \(.applicationName)",
                "Ask \(.applicationName) a question",
            ],
            shortTitle: "Ask Omni",
            systemImageName: "sparkles"
        )
        AppShortcut(
            intent: AnalyzeImageWithOmniIntent(),
            phrases: [
                "Analyze image with \(.applicationName)",
                "Ask \(.applicationName) about my screen",
            ],
            shortTitle: "Analyze Image",
            systemImageName: "text.viewfinder"
        )
        AppShortcut(
            intent: StopOmniSessionIntent(),
            phrases: [
                "Stop \(.applicationName)",
            ],
            shortTitle: "Stop Omni",
            systemImageName: "stop.circle.fill"
        )
    }

    static let shortcutTileColor: ShortcutTileColor = .purple
}
