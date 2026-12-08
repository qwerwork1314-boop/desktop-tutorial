import ActivityKit
import AppIntents
import SwiftUI
import WidgetKit

/// Dynamic Island + Lock Screen presentation of an Omni session.
///
/// What iOS allows here (and what this widget does NOT try to do):
/// - The system decides when the island is compact, minimal or expanded. An app
///   cannot force the island to expand or draw outside these regions.
/// - Views are archived snapshots refreshed when the app posts an update, so the
///   waveform shows coarse level samples instead of a 60 fps audio waveform.
struct OmniLiveActivityWidget: Widget {
    var body: some WidgetConfiguration {
        ActivityConfiguration(for: OmniActivityAttributes.self) { context in
            OmniLockScreenView(context: context)
                .activityBackgroundTint(Color.black.opacity(0.82))
                .activitySystemActionForegroundColor(.white)
                .widgetURL(OmniWidgetLinks.voice)
        } dynamicIsland: { context in
            let theme = context.attributes.theme
            let state = context.state
            return DynamicIsland {
                DynamicIslandExpandedRegion(.leading) {
                    HStack(spacing: 8) {
                        OmniOrbGlyph(theme: theme, phase: state.phase)
                            .frame(width: 36, height: 36)
                        if context.attributes.showModelName {
                            Text(context.attributes.modelName)
                                .font(.caption2.weight(.semibold))
                                .foregroundStyle(.secondary)
                                .lineLimit(1)
                                .minimumScaleFactor(0.7)
                        }
                    }
                    .padding(.leading, 4)
                }
                DynamicIslandExpandedRegion(.trailing) {
                    VStack(alignment: .trailing, spacing: 2) {
                        MicStatusBadge(active: state.micActive, phase: state.phase)
                        Text(context.attributes.startedAt, style: .timer)
                            .font(.caption2.monospacedDigit())
                            .foregroundStyle(.secondary)
                            .multilineTextAlignment(.trailing)
                            .frame(maxWidth: 56, alignment: .trailing)
                    }
                    .padding(.trailing, 4)
                }
                DynamicIslandExpandedRegion(.center) {
                    PhaseHeadline(state: state)
                }
                DynamicIslandExpandedRegion(.bottom) {
                    VStack(spacing: 8) {
                        WaveformBarsGlyph(levels: state.levels, theme: theme, active: state.phase == .listening || state.phase == .speaking)
                            .frame(height: 22)
                        if context.attributes.showTranscript, !state.detail.isEmpty {
                            Text(state.detail)
                                .font(.footnote)
                                .lineLimit(2)
                                .multilineTextAlignment(.center)
                                .foregroundStyle(.white.opacity(0.9))
                                .contentTransition(.opacity)
                        }
                        SessionControls(state: state, theme: theme)
                    }
                    .padding(.horizontal, 4)
                }
            } compactLeading: {
                OmniOrbGlyph(theme: theme, phase: state.phase, showsSymbol: false)
                    .frame(width: 22, height: 22)
            } compactTrailing: {
                CompactPhaseIndicator(state: state, theme: theme)
            } minimal: {
                OmniOrbGlyph(theme: theme, phase: state.phase)
                    .frame(width: 22, height: 22)
            }
            .widgetURL(OmniWidgetLinks.voice)
            .keylineTint(theme.primary)
        }
    }
}

enum OmniWidgetLinks {
    static let voice = URL(string: "omni://voice")!
    static let home = URL(string: "omni://home")!
}

private struct PhaseHeadline: View {
    var state: OmniActivityAttributes.ContentState

    var body: some View {
        VStack(spacing: 2) {
            Text(state.phase.title)
                .font(.headline)
                .foregroundStyle(.white)
                .lineLimit(1)
                .minimumScaleFactor(0.75)
                .contentTransition(.identity)
            if state.phase == .executingTool, let tool = state.toolName {
                Text(tool)
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
            } else if state.stepCount > 1 {
                Text("Step \(state.stepIndex) of \(state.stepCount)")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
        }
    }
}

private struct MicStatusBadge: View {
    var active: Bool
    var phase: AssistantPhase

    var body: some View {
        Image(systemName: active ? "mic.fill" : "mic.slash.fill")
            .font(.caption.weight(.bold))
            .foregroundStyle(active ? Color.orange : Color.secondary)
            .accessibilityLabel(active ? Text("Microphone on") : Text("Microphone off"))
    }
}

private struct CompactPhaseIndicator: View {
    var state: OmniActivityAttributes.ContentState
    var theme: OmniTheme

    var body: some View {
        switch state.phase {
        case .listening, .speaking:
            WaveformBarsGlyph(levels: Array(state.levels.suffix(4)), theme: theme, active: true)
                .frame(width: 22, height: 16)
        default:
            Image(systemName: state.phase.symbolName)
                .font(.caption.weight(.bold))
                .foregroundStyle(theme.tint(for: state.phase))
                .contentTransition(.symbolEffect(.replace))
        }
    }
}

private struct SessionControls: View {
    var state: OmniActivityAttributes.ContentState
    var theme: OmniTheme

    var body: some View {
        HStack(spacing: 10) {
            if state.phase.isStoppable {
                Button(intent: StopOmniSessionIntent()) {
                    Label("Stop", systemImage: "stop.fill")
                        .font(.footnote.weight(.semibold))
                        .frame(maxWidth: .infinity)
                }
                .buttonStyle(.borderedProminent)
                .tint(.red.opacity(0.85))
            }
            Link(destination: OmniWidgetLinks.voice) {
                Label("Open", systemImage: "arrow.up.forward.app")
                    .font(.footnote.weight(.semibold))
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 6)
                    .background(Capsule().fill(Color.white.opacity(0.15)))
            }
        }
    }
}

struct OmniLockScreenView: View {
    let context: ActivityViewContext<OmniActivityAttributes>

    var body: some View {
        let theme = context.attributes.theme
        let state = context.state
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 12) {
                OmniOrbGlyph(theme: theme, phase: state.phase)
                    .frame(width: 40, height: 40)
                VStack(alignment: .leading, spacing: 2) {
                    HStack(spacing: 6) {
                        Text(state.phase.title)
                            .font(.headline)
                        if state.micActive {
                            Image(systemName: "mic.fill")
                                .font(.caption)
                                .foregroundStyle(.orange)
                        }
                    }
                    if context.attributes.showModelName {
                        Text(context.attributes.modelName)
                            .font(.caption)
                            .foregroundStyle(.secondary)
                            .lineLimit(1)
                    }
                }
                Spacer(minLength: 8)
                Text(context.attributes.startedAt, style: .timer)
                    .font(.caption.monospacedDigit())
                    .foregroundStyle(.secondary)
                    .multilineTextAlignment(.trailing)
                    .frame(maxWidth: 60, alignment: .trailing)
            }
            WaveformBarsGlyph(levels: state.levels, theme: theme, active: state.phase == .listening || state.phase == .speaking)
                .frame(height: 20)
            if context.attributes.showTranscript, !state.detail.isEmpty {
                Text(state.detail)
                    .font(.subheadline)
                    .lineLimit(2)
            }
            if state.phase.isStoppable {
                Button(intent: StopOmniSessionIntent()) {
                    Label("Stop", systemImage: "stop.fill")
                        .font(.footnote.weight(.semibold))
                }
                .buttonStyle(.borderedProminent)
                .tint(.red.opacity(0.85))
            }
        }
        .padding(16)
        .foregroundStyle(.white)
    }
}

#Preview("Expanded", as: .dynamicIsland(.expanded), using: OmniActivityAttributes.preview) {
    OmniLiveActivityWidget()
} contentStates: {
    OmniActivityAttributes.ContentState.previewListening
    OmniActivityAttributes.ContentState.previewTool
}

#Preview("Lock Screen", as: .content, using: OmniActivityAttributes.preview) {
    OmniLiveActivityWidget()
} contentStates: {
    OmniActivityAttributes.ContentState.previewListening
}

extension OmniActivityAttributes {
    static var preview: OmniActivityAttributes {
        OmniActivityAttributes(
            sessionID: "preview",
            modelName: "Preview model",
            startedAt: .now,
            themeRaw: OmniTheme.aurora.rawValue,
            showTranscript: true,
            showModelName: true
        )
    }
}

extension OmniActivityAttributes.ContentState {
    static var previewListening: Self {
        var state = Self.initial(micActive: true)
        state.phase = .listening
        state.detail = "Remind me to call the dentist tomorrow at 9"
        state.levels = [0.2, 0.5, 0.8, 0.4, 0.9, 0.6, 0.3, 0.7, 0.5, 0.25, 0.6, 0.35]
        return state
    }

    static var previewTool: Self {
        var state = Self.initial()
        state.phase = .executingTool
        state.toolName = "Create reminder"
        state.stepIndex = 1
        state.stepCount = 2
        return state
    }
}
