import OmniKit
import SwiftData
import SwiftUI

struct HistoryView: View {
    @Environment(AssistantCoordinator.self) private var coordinator
    @Environment(SettingsStore.self) private var settings
    @Query(sort: \ConversationRecord.updatedAt, order: .reverse) private var conversations: [ConversationRecord]
    @State private var search = ""

    private var filtered: [ConversationRecord] {
        guard !search.isEmpty else { return conversations }
        return conversations.filter { $0.title.localizedCaseInsensitiveContains(search) }
    }

    var body: some View {
        NavigationStack {
            List {
                if !settings.settings.privacy.storeHistory {
                    Label("History is off. Turn it on in Settings › Privacy.", systemImage: "eye.slash")
                        .foregroundStyle(.secondary)
                }
                ForEach(filtered) { conversation in
                    NavigationLink {
                        ConversationDetailView(conversation: conversation)
                    } label: {
                        VStack(alignment: .leading, spacing: 4) {
                            HStack {
                                Image(systemName: icon(conversation.mode))
                                    .foregroundStyle(.secondary)
                                Text(conversation.title).lineLimit(1)
                            }
                            Text("\(conversation.updatedAt.formatted(date: .abbreviated, time: .shortened)) · \(conversation.modelName)")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                                .lineLimit(1)
                        }
                    }
                }
                .onDelete { offsets in
                    for index in offsets { PersistenceController.shared.delete(filtered[index]) }
                }
            }
            .overlay {
                if conversations.isEmpty {
                    ContentUnavailableView("No conversations yet", systemImage: "bubble.left.and.bubble.right", description: Text("Your voice and text conversations appear here."))
                }
            }
            .searchable(text: $search)
            .navigationTitle("History")
        }
    }

    private func icon(_ mode: String) -> String {
        switch mode {
        case "voice", "realtime": "waveform"
        case "shortcut": "square.2.layers.3d"
        default: "text.bubble"
        }
    }
}

struct ConversationDetailView: View {
    @Environment(AssistantCoordinator.self) private var coordinator
    let conversation: ConversationRecord

    var body: some View {
        List {
            ForEach(conversation.sortedMessages.filter { $0.role != "tool" && !$0.text.isEmpty }) { message in
                VStack(alignment: .leading, spacing: 4) {
                    Text(message.role == "user" ? String(localized: "You") : "Omni")
                        .font(.caption.weight(.semibold))
                        .foregroundStyle(message.role == "user" ? Color.accentColor : .secondary)
                    Text(LocalizedStringKey(message.text))
                        .textSelection(.enabled)
                }
                .padding(.vertical, 2)
            }
        }
        .navigationTitle(conversation.title)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .primaryAction) {
                Button("Continue") {
                    coordinator.presentTextSession(conversation: conversation.id)
                }
            }
        }
    }
}

struct ActivityLogView: View {
    @Query(sort: \TaskLogRecord.date, order: .reverse) private var records: [TaskLogRecord]

    var body: some View {
        NavigationStack {
            List(records) { record in
                VStack(alignment: .leading, spacing: 4) {
                    HStack(spacing: 8) {
                        statusIcon(record.status)
                        Text(record.displayName).font(.body.weight(.medium))
                        Spacer()
                        if record.verified {
                            Label("Verified", systemImage: "checkmark.seal.fill")
                                .labelStyle(.iconOnly)
                                .foregroundStyle(.green)
                                .accessibilityLabel(Text("Verified"))
                        }
                        Text("\(record.durationMilliseconds) ms")
                            .font(.caption.monospacedDigit())
                            .foregroundStyle(.secondary)
                    }
                    Text(record.summary)
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                    HStack(spacing: 6) {
                        Text(record.date.formatted(date: .abbreviated, time: .standard))
                        Text("·")
                        Text(record.source)
                        if record.userApproved == true {
                            Text("·")
                            Text("Approved by you")
                        }
                    }
                    .font(.caption2)
                    .foregroundStyle(.tertiary)
                    if !record.argumentsJSON.isEmpty {
                        Text(record.argumentsJSON)
                            .font(.caption2.monospaced())
                            .foregroundStyle(.tertiary)
                            .lineLimit(3)
                    }
                }
                .padding(.vertical, 2)
            }
            .overlay {
                if records.isEmpty {
                    ContentUnavailableView("No actions yet", systemImage: "checklist", description: Text("Every action Omni takes on your device is logged here with its result."))
                }
            }
            .navigationTitle("Activity")
        }
    }

    @ViewBuilder
    private func statusIcon(_ raw: String) -> some View {
        ToolExecutionRecordStatusView(status: ToolExecutionRecord.Status(rawValue: raw) ?? .failed)
    }
}
