import ActivityKit
import AVFoundation
import Speech
import SwiftUI

/// Start screen: one tap to talk, setup checklist, quick tips.
struct HomeView: View {
    @Environment(AssistantCoordinator.self) private var coordinator
    @Environment(SettingsStore.self) private var settings

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(spacing: 28) {
                    OrbButton(theme: settings.settings.island.theme, phase: coordinator.phase) {
                        Task { await coordinator.activateVoiceSession(source: .inApp) }
                    }
                    .padding(.top, 24)

                    VStack(spacing: 6) {
                        Text("Tap to talk")
                            .font(.title2.weight(.semibold))
                        if let profile = settings.profile(for: settings.settings.voice.mode == .realtime ? .realtime : .voice) {
                            Text("\(profile.name) · \(profile.displayModel)")
                                .font(.subheadline)
                                .foregroundStyle(.secondary)
                        }
                    }

                    HStack(spacing: 12) {
                        Button {
                            coordinator.presentTextSession()
                        } label: {
                            Label("Type", systemImage: "keyboard")
                                .frame(maxWidth: .infinity)
                        }
                        NavigationLink {
                            HardwareButtonGuideView()
                        } label: {
                            Label("Action Button", systemImage: "button.vertical.right.press")
                                .frame(maxWidth: .infinity)
                        }
                    }
                    .buttonStyle(.bordered)
                    .controlSize(.large)

                    SetupChecklist()

                    TipsCard()
                }
                .padding(.horizontal, 20)
                .padding(.bottom, 32)
            }
            .navigationTitle("Omni")
            .background(
                RadialGradient(colors: [settings.settings.island.theme.primary.opacity(0.18), .clear], center: .top, startRadius: 0, endRadius: 500)
                    .ignoresSafeArea()
            )
        }
    }
}

/// What still needs to be set up before Omni works hands-free.
struct SetupChecklist: View {
    @Environment(SettingsStore.self) private var settings
    @Environment(\.scenePhase) private var scenePhase
    @State private var micGranted = false
    @State private var speechGranted = false
    @State private var activitiesEnabled = false

    var body: some View {
        let modelReady = settings.isUsable(settings.profile(for: .voice))
        let allDone = modelReady && micGranted && speechGranted && activitiesEnabled
        if !allDone {
            VStack(alignment: .leading, spacing: 14) {
                Text("Finish setting up")
                    .font(.headline)
                item(done: modelReady, title: "Add an AI model", detail: "Settings › Models", destination: AnyView(ProvidersView()))
                item(done: micGranted, title: "Allow the microphone", detail: "Needed for voice sessions", destination: AnyView(PermissionsView()))
                item(done: speechGranted, title: "Allow speech recognition", detail: "Turns your voice into text on device", destination: AnyView(PermissionsView()))
                item(done: activitiesEnabled, title: "Allow Live Activities", detail: "Shows Omni in the Dynamic Island", destination: AnyView(PermissionsView()))
            }
            .padding(18)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(.thinMaterial, in: RoundedRectangle(cornerRadius: 22, style: .continuous))
            .onAppear(perform: refresh)
            .onChange(of: scenePhase) { refresh() }
        } else {
            Color.clear.frame(height: 0).onChange(of: scenePhase) { refresh() }
        }
    }

    private func item(done: Bool, title: LocalizedStringKey, detail: LocalizedStringKey, destination: AnyView) -> some View {
        NavigationLink {
            destination
        } label: {
            HStack(spacing: 12) {
                Image(systemName: done ? "checkmark.circle.fill" : "circle")
                    .foregroundStyle(done ? .green : .secondary)
                    .font(.title3)
                VStack(alignment: .leading, spacing: 2) {
                    Text(title).foregroundStyle(.primary)
                    Text(detail).font(.caption).foregroundStyle(.secondary)
                }
                Spacer()
                Image(systemName: "chevron.right").font(.caption).foregroundStyle(.tertiary)
            }
        }
        .disabled(done)
    }

    private func refresh() {
        micGranted = AVAudioApplication.shared.recordPermission == .granted
        speechGranted = SFSpeechRecognizer.authorizationStatus() == .authorized
        activitiesEnabled = ActivityAuthorizationInfo().areActivitiesEnabled
    }
}

struct TipsCard: View {
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Try saying")
                .font(.headline)
            ForEach(tips.indices, id: \.self) { index in
                Label(tips[index], systemImage: "quote.bubble")
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
            }
        }
        .padding(18)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(.thinMaterial, in: RoundedRectangle(cornerRadius: 22, style: .continuous))
    }

    private var tips: [LocalizedStringKey] {
        var tips: [LocalizedStringKey] = [
            "“Set a timer for 12 minutes for the pasta.”",
            "“What's on my calendar tomorrow?”",
            "“Remind me to buy milk when I get home tonight at 7.”",
            "“Text Alex that I'm running 10 minutes late.”",
            "“幫我設定明天早上七點的鬧鐘。”",
        ]
        #if OMNI_HOMEKIT
        tips.append("“Turn off the living room lights.”")
        #endif
        return tips
    }
}
