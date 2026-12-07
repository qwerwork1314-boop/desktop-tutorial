import OmniKit
import SwiftUI

/// Icon for a tool execution status.
struct ToolExecutionRecordStatusView: View {
    typealias Status = ToolExecutionRecord.Status
    var status: Status?

    var body: some View {
        Group {
            switch status {
            case nil:
                ProgressView().controlSize(.mini)
            case .succeeded:
                Image(systemName: "checkmark.circle.fill").foregroundStyle(.green)
            case .handedOff:
                Image(systemName: "arrow.up.forward.app.fill").foregroundStyle(.blue)
            case .declined:
                Image(systemName: "hand.raised.fill").foregroundStyle(.orange)
            case .blocked, .unavailable:
                Image(systemName: "nosign").foregroundStyle(.orange)
            case .timedOut:
                Image(systemName: "clock.badge.exclamationmark").foregroundStyle(.orange)
            default:
                Image(systemName: "xmark.octagon.fill").foregroundStyle(.red)
            }
        }
        .font(.footnote)
    }
}

extension ToolExecutionRecord.Status {
    var title: LocalizedStringResource {
        switch self {
        case .succeeded: "Succeeded"
        case .handedOff: "Handed off"
        case .failed: "Failed"
        case .declined: "Declined"
        case .blocked: "Blocked"
        case .invalidArguments: "Invalid input"
        case .unknownTool: "Unknown tool"
        case .unavailable: "Unavailable"
        case .timedOut: "Timed out"
        }
    }
}

extension ToolRisk {
    var title: LocalizedStringResource {
        switch self {
        case .safe: "Safe"
        case .privacy: "Personal data"
        case .sensitive: "Sensitive"
        case .destructive: "Destructive"
        case .financial: "Financial"
        }
    }

    var color: Color {
        switch self {
        case .safe: .green
        case .privacy: .teal
        case .sensitive: .orange
        case .destructive: .red
        case .financial: .pink
        }
    }
}

extension ConfirmationPolicy {
    var title: LocalizedStringResource {
        switch self {
        case .automatic: "Automatic"
        case .always: "Always ask"
        case .never: "Never ask"
        }
    }
}

/// Approval card for sensitive actions.
struct ConfirmationCard: View {
    let request: ConfirmationRequest
    var onAnswer: (Bool) -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 8) {
                Image(systemName: request.risk >= .destructive ? "exclamationmark.triangle.fill" : "checkmark.shield.fill")
                    .foregroundStyle(request.risk.color)
                Text(request.displayName)
                    .font(.headline)
                Spacer()
                Text(request.risk.title)
                    .font(.caption.weight(.semibold))
                    .padding(.horizontal, 8)
                    .padding(.vertical, 3)
                    .background(request.risk.color.opacity(0.18), in: Capsule())
            }
            Text(request.prompt)
                .font(.body)
                .fixedSize(horizontal: false, vertical: true)
            if request.reason == .untrustedContext {
                Label("This request follows content from outside sources. Check it carefully.", systemImage: "info.circle")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
            HStack(spacing: 12) {
                Button(role: .cancel) { onAnswer(false) } label: {
                    Text("Don't allow").frame(maxWidth: .infinity)
                }
                .buttonStyle(.bordered)
                Button { onAnswer(true) } label: {
                    Text("Allow").frame(maxWidth: .infinity)
                }
                .buttonStyle(.borderedProminent)
            }
            .controlSize(.large)
            Text("You can also say “yes” or “no”.")
                .font(.caption)
                .foregroundStyle(.secondary)
        }
        .padding(18)
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 24, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 24, style: .continuous).strokeBorder(.white.opacity(0.12)))
        .shadow(color: .black.opacity(0.35), radius: 24, y: 10)
    }
}

/// Shows a task plan's steps.
struct PlanView: View {
    let plan: TaskPlan

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            ForEach(Array(plan.steps.enumerated()), id: \.offset) { _, step in
                HStack(spacing: 8) {
                    Image(systemName: icon(step.status))
                        .foregroundStyle(color(step.status))
                        .font(.footnote)
                    Text(step.title)
                        .font(.footnote)
                        .strikethrough(step.status == .skipped)
                        .foregroundStyle(step.status == .completed ? .secondary : .primary)
                }
            }
        }
        .padding(12)
        .background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: 16, style: .continuous))
    }

    private func icon(_ status: TaskPlan.StepStatus) -> String {
        switch status {
        case .pending: "circle"
        case .inProgress: "circle.dotted"
        case .completed: "checkmark.circle.fill"
        case .failed: "xmark.circle.fill"
        case .skipped: "minus.circle"
        }
    }

    private func color(_ status: TaskPlan.StepStatus) -> Color {
        switch status {
        case .completed: .green
        case .failed: .red
        case .inProgress: .purple
        default: .secondary
        }
    }
}
