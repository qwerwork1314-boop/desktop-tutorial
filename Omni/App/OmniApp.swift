import SwiftData
import SwiftUI

@main
struct OmniApp: App {
    @State private var coordinator = AssistantCoordinator.shared
    @State private var settings = SettingsStore.shared
    @Environment(\.scenePhase) private var scenePhase

    init() {
        Haptics.prepare()
    }

    var body: some Scene {
        WindowGroup {
            RootView()
                .environment(coordinator)
                .environment(settings)
                .modelContainer(PersistenceController.shared.container)
                .tint(settings.settings.island.theme.primary)
                .onOpenURL { url in
                    coordinator.handle(url: url)
                }
        }
        .onChange(of: scenePhase) { _, phase in
            if phase == .active { coordinator.sceneBecameActive() }
        }
    }
}
