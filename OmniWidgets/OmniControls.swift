import AppIntents
import SwiftUI
import WidgetKit

/// A control that starts Omni. People can place it in Control Center, on the
/// Lock Screen, or on the Action Button (Settings › Action Button › Controls).
struct OmniStartControl: ControlWidget {
    static let kind = "com.omniassistant.control.start"

    var body: some ControlWidgetConfiguration {
        StaticControlConfiguration(kind: Self.kind) {
            ControlWidgetButton(action: OpenOmniIntent(mode: .voice)) {
                Label("Omni", systemImage: "waveform.circle.fill")
            }
        }
        .displayName("Start Omni")
        .description("Starts a voice session with Omni.")
    }
}

/// A control that stops a running session without opening the app.
struct OmniStopControl: ControlWidget {
    static let kind = "com.omniassistant.control.stop"

    var body: some ControlWidgetConfiguration {
        StaticControlConfiguration(kind: Self.kind) {
            ControlWidgetButton(action: StopOmniSessionIntent()) {
                Label("Stop Omni", systemImage: "stop.circle.fill")
            }
        }
        .displayName("Stop Omni")
        .description("Stops the current Omni session and turns off the microphone.")
    }
}
