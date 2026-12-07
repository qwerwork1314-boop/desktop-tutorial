import SwiftUI

@main
struct OmniApp: App {
    @State private var coordinator = AssistantCoordinator.shared

    var body: some Scene {
        WindowGroup {
            RootView()
                .environment(coordinator)
                .onOpenURL { url in
                    coordinator.handle(url: url)
                }
        }
    }
}
