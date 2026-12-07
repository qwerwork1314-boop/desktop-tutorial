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
