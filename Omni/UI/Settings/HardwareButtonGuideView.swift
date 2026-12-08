import SwiftUI

/// How to start Omni from hardware buttons, controls and Siri — and what iOS
/// does not allow.
struct HardwareButtonGuideView: View {
    @Environment(AssistantCoordinator.self) private var coordinator
    @State private var previewFailed = false

    var body: some View {
        List {
            Section("Test without an API key") {
                Button {
                    Task { previewFailed = !(await coordinator.previewDynamicIsland()) }
                } label: {
                    Label("Preview Omni", systemImage: "capsule.fill")
                }
                Text("Assign Preview Omni in Settings › Action Button › Shortcut. Long-press the Action Button, then look at the Dynamic Island. The preview uses no microphone or model and is scheduled to end after 20 seconds.")
                Text("After the preview works, switch the shortcut to Start Omni and configure a model to use voice.")
            }
            Section {
                step(1, "Open the iOS Settings app › Action Button.")
                step(2, "Swipe to “Controls” and choose Omni › Start Omni — or swipe to “Shortcut” and choose Omni › Start Omni.")
                step(3, "Press and hold the Action Button: Omni opens straight into listening and appears in the Dynamic Island.")
                step(4, "Press it again to stop. You can also tap Stop in the Dynamic Island or on the Lock Screen.")
            } header: {
                Label("Action Button (recommended)", systemImage: "button.vertical.right.press")
            } footer: {
                Text("iOS requires apps to be in the foreground to use the microphone, so the Action Button briefly brings Omni on screen. This is the fastest supported path.")
            }

            Section {
                step(1, "Use “Ask Omni” in the Shortcuts app, Spotlight or Siri (“Ask Omni”).")
                step(2, "Omni answers in the background and shows progress in the Dynamic Island; Siri or Shortcuts reads the reply.")
                step(3, "Background requests can set timers and alarms, manage reminders and calendars, and control music. Calls, messages, opening apps, Home and Shortcut tools need the voice session.")
            } header: {
                Label("Quick requests without opening Omni", systemImage: "bolt.fill")
            }

            Section {
                step(1, "Create a shortcut: Take Screenshot → Analyze Image with Omni.")
                step(2, "Assign it to the Action Button or to Back Tap (Settings › Accessibility › Touch › Back Tap).")
            } header: {
                Label("Ask about your screen", systemImage: "text.viewfinder")
            }

            Section {
                step(1, "Open Control Center, tap +, then Add a Control › Omni.")
                step(2, "Add “Start Omni” or “Stop Omni”. The same controls work on the Lock Screen.")
            } header: {
                Label("Control Center & Lock Screen", systemImage: "switch.2")
            }

            Section {
                #if OMNI_SIDE_BUTTON
                Label("This build includes the Side Button assistant integration.", systemImage: "checkmark.seal")
                Text("Where Apple offers it, choose Omni in Settings › Apps › Side Button (or Settings › Siri). It needs the com.apple.developer.side-button-access.allow entitlement, which Apple grants per app, and is currently limited to certain regions (Japan). It does not work with free or sideloading signing.")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                #else
                Label("Not included in this build.", systemImage: "xmark.seal")
                Text("Pressing and holding the side button opens Siri. Apple lets a third-party voice assistant replace that only in some regions and only for apps with a special Apple entitlement. Omni has an optional “SideButton” build for that case; the standard build does not need it.")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                #endif
            } header: {
                Label("Side button", systemImage: "button.vertical.left.press")
            }

            Section {
                Text("Omni cannot replace Siri's own interface, listen for a wake word while closed, force the Dynamic Island to expand, or draw over other apps. It uses only the public iOS features above.")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            } header: {
                Text("What iOS does not allow")
            }
        }
        .navigationTitle("Activation")
        .alert("Preview could not start. Check Live Activities or stop the current Omni session.", isPresented: $previewFailed) {
            Button("OK", role: .cancel) {}
        }
    }

    private func step(_ number: Int, _ text: LocalizedStringKey) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 12) {
            Text("\(number)")
                .font(.footnote.weight(.bold))
                .frame(width: 22, height: 22)
                .background(Color.accentColor.opacity(0.2), in: Circle())
            Text(text)
        }
    }
}
