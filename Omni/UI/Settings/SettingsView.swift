import OmniKit
import SwiftUI

/// The management center.
struct SettingsView: View {
    @Environment(SettingsStore.self) private var settings

    var body: some View {
        NavigationStack {
            List {
                Section("Assistant") {
                    NavigationLink { ProvidersView() } label: {
                        row("Models & providers", "cpu", .purple, detail: "\(settings.settings.profiles.count)")
                    }
                    NavigationLink { ModelRolesView() } label: {
                        row("Default models", "square.stack.3d.up", .indigo)
                    }
                    NavigationLink { VoiceSettingsView() } label: {
                        row("Voice", "waveform", .pink)
                    }
                    NavigationLink { CustomInstructionsView() } label: {
                        row("Custom instructions", "text.quote", .gray)
                    }
                }
                Section("Activation") {
                    NavigationLink { HardwareButtonGuideView() } label: {
                        row("Action Button & controls", "button.vertical.right.press", .orange)
                    }
                    NavigationLink { IslandSettingsView() } label: {
                        row("Dynamic Island", "capsule.fill", .black)
                    }
                }
                Section("Actions") {
                    NavigationLink { BuiltInToolsView() } label: {
                        row("Device actions", "hand.tap", .blue)
                    }
                    NavigationLink { ShortcutToolsView() } label: {
                        row("Shortcut tools", "square.2.layers.3d", .teal, detail: "\(settings.settings.shortcutTools.count)")
                    }
                    NavigationLink { AppLaunchersView() } label: {
                        row("Apps Omni can open", "apps.iphone", .green)
                    }
                }
                Section("Privacy & data") {
                    NavigationLink { PermissionsView() } label: {
                        row("Permissions", "lock.shield", .blue)
                    }
                    NavigationLink { PrivacySettingsView() } label: {
                        row("Privacy", "hand.raised.fill", .indigo)
                    }
                    NavigationLink { UsageView() } label: {
                        row("API usage", "chart.bar.xaxis", .mint)
                    }
                    NavigationLink { PerformanceView() } label: {
                        row("Performance", "speedometer", .red)
                    }
                }
                Section {
                    NavigationLink { AboutView() } label: {
                        row("About Omni", "info.circle", .gray)
                    }
                }
            }
            .navigationTitle("Settings")
        }
    }

    private func row(_ title: LocalizedStringKey, _ symbol: String, _ color: Color, detail: String? = nil) -> some View {
        HStack(spacing: 12) {
            Image(systemName: symbol)
                .font(.footnote.weight(.semibold))
                .foregroundStyle(.white)
                .frame(width: 28, height: 28)
                .background(color.gradient, in: RoundedRectangle(cornerRadius: 7, style: .continuous))
            Text(title)
            Spacer()
            if let detail {
                Text(detail).foregroundStyle(.secondary)
            }
        }
    }
}

struct CustomInstructionsView: View {
    @Environment(SettingsStore.self) private var settings

    var body: some View {
        @Bindable var settings = settings
        Form {
            Section {
                TextEditor(text: $settings.settings.customInstructions)
                    .frame(minHeight: 220)
            } footer: {
                Text("Tell Omni about yourself and how to answer (for example your name, units, or tone). These instructions cannot turn off Omni's safety rules.")
            }
        }
        .navigationTitle("Custom instructions")
    }
}

struct ModelRolesView: View {
    @Environment(SettingsStore.self) private var settings

    var body: some View {
        Form {
            ForEach(ModelRole.allCases) { role in
                Section {
                    Picker(selection: binding(for: role)) {
                        Text("Not set").tag(UUID?.none)
                        ForEach(candidates(for: role)) { profile in
                            Text("\(profile.name) · \(profile.displayModel)").tag(UUID?.some(profile.id))
                        }
                    } label: {
                        Text(role.title)
                    }
                } footer: {
                    Text(role.footnote)
                }
            }
        }
        .navigationTitle("Default models")
    }

    private func candidates(for role: ModelRole) -> [ProviderProfile] {
        switch role {
        case .realtime: settings.settings.profiles.filter { $0.kind.supportsRealtimeVoice }
        case .speech: settings.settings.profiles.filter { $0.kind.supportsSpeechEndpoint }
        default: settings.settings.profiles
        }
    }

    private func binding(for role: ModelRole) -> Binding<UUID?> {
        Binding(
            get: { settings.settings.roleAssignments[role.rawValue] },
            set: { settings.assign($0, to: role) }
        )
    }
}
