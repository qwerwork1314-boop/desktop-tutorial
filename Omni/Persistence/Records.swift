import Foundation
import SwiftData
import OmniKit

/// A conversation (text chat, voice session or Shortcuts request).
@Model
final class ConversationRecord {
    @Attribute(.unique) var id: UUID
    var createdAt: Date
    var updatedAt: Date
    var title: String
    /// "text", "voice", "realtime" or "shortcut".
    var mode: String
    var modelName: String
    @Relationship(deleteRule: .cascade, inverse: \MessageRecord.conversation)
    var messages: [MessageRecord] = []

    init(id: UUID = UUID(), title: String, mode: String, modelName: String, createdAt: Date = .now) {
        self.id = id
        self.createdAt = createdAt
        self.updatedAt = createdAt
        self.title = title
        self.mode = mode
        self.modelName = modelName
    }

    var sortedMessages: [MessageRecord] {
        messages.sorted { $0.createdAt < $1.createdAt }
    }
}

/// One message. `payload` keeps the full `LLMMessage` (tool calls, native
/// provider blocks) so a conversation can be continued with full context.
@Model
final class MessageRecord {
    @Attribute(.unique) var id: UUID
    var createdAt: Date
    /// "user", "assistant" or "tool".
    var role: String
    var text: String
    @Attribute(.externalStorage) var payload: Data?
    var conversation: ConversationRecord?

    init(message: LLMMessage, createdAt: Date = .now) {
        id = message.id
        self.createdAt = createdAt
        role = message.role.rawValue
        text = message.toolResult?.content ?? message.text
        payload = try? JSONEncoder().encode(message)
    }

    var llmMessage: LLMMessage? {
        guard let payload else { return nil }
        return try? JSONDecoder().decode(LLMMessage.self, from: payload)
    }
}

/// One tool execution, for the task log.
@Model
final class TaskLogRecord {
    @Attribute(.unique) var id: UUID
    var date: Date
    var sessionID: String
    var toolName: String
    var displayName: String
    var status: String
    var summary: String
    var verified: Bool
    var argumentsJSON: String
    var durationMilliseconds: Int
    var confirmationReason: String
    var userApproved: Bool?
    var source: String

    init(record: ToolExecutionRecord, sessionID: String, source: String, includeArguments: Bool) {
        id = UUID()
        date = record.startedAt
        self.sessionID = sessionID
        toolName = record.toolName
        displayName = record.displayName
        status = record.status.rawValue
        summary = record.summary
        verified = record.verified
        argumentsJSON = includeArguments ? String(record.argumentsJSON.prefix(4000)) : ""
        durationMilliseconds = record.durationMilliseconds
        confirmationReason = record.confirmationReason.rawValue
        userApproved = record.userApproved
        self.source = source
    }
}

/// Token usage of one model request (or one realtime response).
@Model
final class UsageRecord {
    @Attribute(.unique) var id: UUID
    var date: Date
    var profileID: UUID
    var profileName: String
    var modelID: String
    var inputTokens: Int
    var outputTokens: Int
    var requests: Int
    var estimatedCostUSD: Double?

    init(profile: ProviderProfile, usage: TokenUsage, requests: Int = 1, date: Date = .now) {
        id = UUID()
        self.date = date
        profileID = profile.id
        profileName = profile.name
        modelID = profile.modelID
        inputTokens = usage.inputTokens
        outputTokens = usage.outputTokens
        self.requests = requests
        estimatedCostUSD = SpendingLimiter.estimatedCost(inputTokens: usage.inputTokens, outputTokens: usage.outputTokens, limit: profile.spending)
    }
}
