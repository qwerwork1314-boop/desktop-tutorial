import SwiftUI

struct RootView: View {
    @Environment(AssistantCoordinator.self) private var coordinator

    var body: some View {
        NavigationStack {
            VStack(spacing: 24) {
                OmniOrbGlyph(theme: .aurora, phase: coordinator.phase)
                    .frame(width: 120, height: 120)
                Button("Start Omni") {
                    Task { await coordinator.activateVoiceSession(source: .inApp) }
                }
                .buttonStyle(.borderedProminent)
                Button("Stop") {
                    Task { await coordinator.stopEverything(reason: .userStopped) }
                }
            }
            .navigationTitle("Omni")
        }
    }
}
