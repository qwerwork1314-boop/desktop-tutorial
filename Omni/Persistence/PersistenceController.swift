import Foundation
import OSLog
import SwiftData
import OmniKit

/// SwiftData storage for history, task logs and usage statistics.
@MainActor
final class PersistenceController {
    static let shared = PersistenceController()

    let container: ModelContainer
    private let logger = Logger(subsystem: "Omni", category: "Persistence")
    var context: ModelContext { container.mainContext }

    init(inMemory: Bool = false) {
        let schema = SwiftData.Schema([ConversationRecord.self, MessageRecord.self, TaskLogRecord.self, UsageRecord.self])
        let configuration = ModelConfiguration("Omni", schema: schema, isStoredInMemoryOnly: inMemory, cloudKitDatabase: .none)
        do {
            container = try ModelContainer(for: schema, configurations: [configuration])
        } catch {
            Logger(subsystem: "Omni", category: "Persistence")
                .error("Falling back to in-memory store: \(error.localizedDescription, privacy: .public)")
            let memory = ModelConfiguration("OmniMemory", schema: schema, isStoredInMemoryOnly: true, cloudKitDatabase: .none)
            // An in-memory container with a valid schema cannot fail.
            container = try! ModelContainer(for: schema, configurations: [memory])
        }
    }

    private func save() {
        do {
            try context.save()
        } catch {
            logger.error("Save failed: \(error.localizedDescription, privacy: .public)")
        }
    }

    // MARK: Conversations

    func conversation(id: UUID) -> ConversationRecord? {
        var descriptor = FetchDescriptor<ConversationRecord>(predicate: #Predicate { $0.id == id })
        descriptor.fetchLimit = 1
        return try? context.fetch(descriptor).first
    }

    @discardableResult
    func append(_ messages: [LLMMessage], to conversationID: UUID, title: String, mode: String, modelName: String) -> ConversationRecord? {
        guard SettingsStore.shared.settings.privacy.storeHistory, !messages.isEmpty else { return nil }
        let record: ConversationRecord
        if let existing = conversation(id: conversationID) {
            record = existing
        } else {
            record = ConversationRecord(id: conversationID, title: String(title.prefix(80)), mode: mode, modelName: modelName)
            context.insert(record)
        }
        var timestamp = Date.now
        for message in messages {
            let item = MessageRecord(message: message, createdAt: timestamp)
            item.conversation = record
            context.insert(item)
            timestamp = timestamp.addingTimeInterval(0.001)
        }
        record.updatedAt = .now
        record.modelName = modelName
        save()
        return record
    }

    func delete(_ conversation: ConversationRecord) {
        context.delete(conversation)
        save()
    }

    // MARK: Task log

    func log(_ records: [ToolExecutionRecord], sessionID: String, source: String) {
        guard !records.isEmpty else { return }
        let includeArguments = SettingsStore.shared.settings.privacy.logToolArguments
        for record in records {
            context.insert(TaskLogRecord(record: record, sessionID: sessionID, source: source, includeArguments: includeArguments))
        }
        save()
    }

    // MARK: Usage

    func recordUsage(_ usage: TokenUsage, profile: ProviderProfile, requests: Int = 1) {
        context.insert(UsageRecord(profile: profile, usage: usage, requests: requests))
        save()
    }

    func usageTotals(profileID: UUID, since start: Date) -> UsageTotals {
        let descriptor = FetchDescriptor<UsageRecord>(predicate: #Predicate { $0.profileID == profileID && $0.date >= start })
        let records = (try? context.fetch(descriptor)) ?? []
        return records.reduce(into: UsageTotals()) { total, record in
            total.inputTokens += record.inputTokens
            total.outputTokens += record.outputTokens
            total.requests += record.requests
        }
    }

    func spendingDecision(for profile: ProviderProfile, now: Date = .now) -> SpendingLimiter.Decision {
        let calendar = Calendar.current
        let monthStart = calendar.dateInterval(of: .month, for: now)?.start ?? now
        let dayStart = calendar.startOfDay(for: now)
        return SpendingLimiter.check(
            limit: profile.spending,
            monthToDate: usageTotals(profileID: profile.id, since: monthStart),
            today: usageTotals(profileID: profile.id, since: dayStart)
        )
    }

    // MARK: Retention

    func applyRetention(days: Int, now: Date = .now) {
        guard days > 0 else { return }
        let cutoff = now.addingTimeInterval(-Double(days) * 86_400)
        do {
            try context.delete(model: ConversationRecord.self, where: #Predicate { $0.updatedAt < cutoff })
            try context.delete(model: TaskLogRecord.self, where: #Predicate { $0.date < cutoff })
            save()
        } catch {
            logger.error("Retention cleanup failed: \(error.localizedDescription, privacy: .public)")
        }
    }

    func deleteAllHistory() {
        do {
            try context.delete(model: MessageRecord.self)
            try context.delete(model: ConversationRecord.self)
            try context.delete(model: TaskLogRecord.self)
            save()
        } catch {
            logger.error("Delete failed: \(error.localizedDescription, privacy: .public)")
        }
    }

    func deleteUsage() {
        try? context.delete(model: UsageRecord.self)
        save()
    }
}
