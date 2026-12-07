import ActivityKit
import AlarmKit
import SwiftUI
import WidgetKit

/// Countdown / paused / alerting UI for the alarms and timers Omni schedules
/// with AlarmKit. AlarmKit requires a widget extension that renders this
/// Live Activity when an alarm has a countdown presentation.
struct OmniAlarmLiveActivity: Widget {
    var body: some WidgetConfiguration {
        ActivityConfiguration(for: AlarmAttributes<OmniAlarmMetadata>.self) { context in
            AlarmLockScreenView(context: context)
                .activityBackgroundTint(Color.black.opacity(0.82))
                .activitySystemActionForegroundColor(.white)
        } dynamicIsland: { context in
            DynamicIsland {
                DynamicIslandExpandedRegion(.leading) {
                    Label(context.attributes.metadata?.label ?? String(localized: "Timer"), systemImage: "timer")
                        .font(.caption.weight(.semibold))
                        .lineLimit(1)
                        .foregroundStyle(context.attributes.tintColor)
                }
                DynamicIslandExpandedRegion(.trailing) {
                    AlarmCountdownText(state: context.state)
                        .font(.title3.monospacedDigit().weight(.semibold))
                }
                DynamicIslandExpandedRegion(.bottom) {
                    Text("Scheduled by Omni")
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                }
            } compactLeading: {
                Image(systemName: "timer")
                    .foregroundStyle(context.attributes.tintColor)
            } compactTrailing: {
                AlarmCountdownText(state: context.state)
                    .font(.caption.monospacedDigit())
                    .frame(maxWidth: 52)
            } minimal: {
                Image(systemName: "timer")
                    .foregroundStyle(context.attributes.tintColor)
            }
            .keylineTint(context.attributes.tintColor)
        }
    }
}

private struct AlarmLockScreenView: View {
    let context: ActivityViewContext<AlarmAttributes<OmniAlarmMetadata>>

    var body: some View {
        HStack(spacing: 12) {
            Image(systemName: "timer")
                .font(.title2)
                .foregroundStyle(context.attributes.tintColor)
            VStack(alignment: .leading, spacing: 2) {
                Text(context.attributes.metadata?.label ?? String(localized: "Timer"))
                    .font(.headline)
                Text("Scheduled by Omni")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
            Spacer()
            AlarmCountdownText(state: context.state)
                .font(.title2.monospacedDigit().weight(.semibold))
        }
        .padding(16)
        .foregroundStyle(.white)
    }
}

private struct AlarmCountdownText: View {
    let state: AlarmPresentationState

    var body: some View {
        switch state.mode {
        case .countdown(let countdown):
            Text(timerInterval: Date.now...countdown.fireDate, countsDown: true)
                .multilineTextAlignment(.trailing)
        case .paused(let paused):
            let remaining = max(0, paused.totalCountdownDuration - paused.previouslyElapsedDuration)
            Text(Duration.seconds(remaining).formatted(.time(pattern: .minuteSecond)))
        case .alert:
            Image(systemName: "bell.and.waves.left.and.right.fill")
        @unknown default:
            Image(systemName: "timer")
        }
    }
}
