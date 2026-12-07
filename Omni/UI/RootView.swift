import SwiftUI

struct RootView: View {
    @Environment(AssistantCoordinator.self) private var coordinator

    var body: some View {
        @Bindable var coordinator = coordinator
        TabView {
            Tab("Omni", systemImage: "waveform.circle") {
                HomeView()
            }
            Tab("History", systemImage: "clock.arrow.circlepath") {
                HistoryView()
            }
            Tab("Activity", systemImage: "checklist") {
                ActivityLogView()
            }
            Tab("Settings", systemImage: "gearshape") {
                SettingsView()
            }
        }
        .fullScreenCover(item: $coordinator.presentation) { presentation in
            switch presentation {
            case .voice: VoiceSessionView()
            case .text: TextSessionView()
            }
        }
    }
}
