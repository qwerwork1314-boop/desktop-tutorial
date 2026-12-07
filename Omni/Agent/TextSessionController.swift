import Foundation
import Observation
import OmniKit

/// A typed conversation (with optional images) in the app.
@MainActor
@Observable
final class TextSessionController {
    struct Item: Identifiable, Hashable {
        enum Role: Hashable { case user, assistant, tool, notice }
        let id: UUID
        var role: Role
        var text: String
        var images: [Data] = []
        var toolStatus: ToolExecutionRecord.Status?
        var toolCallID: String?

        init(id: UUID = UUID(), role: Role, text: String, images: [Data] = [], toolStatus: ToolExecutionRecord.Status? = nil, toolCallID: String? = nil) {
            self.id = id
            self.role = role
            self.text = text
            self.images = images
            self.toolStatus = toolStatus
            self.toolCallID = toolCallID
        }
    }

    private(set) var items: [Item] = []
    private(set) var draft = ""
    private(set) var reasoning = ""
    private(set) var isRunning = false
    private(set) var phase: AssistantPhase = .completed
    private(set) var plan: TaskPlan?
    private(set) var modelName = ""
    private(set) var conversationID = UUID()

    private var history: [LLMMessage] = []
    private var contextTainted = false
    private var title = ""
    private var task: Task<Void, Never>?

    func newConversation() {
        cancel()
        items = []
        history = []
        contextTainted = false
        title = ""
        plan = nil
        conversationID = UUID()
    }

    func load(_ record: ConversationRecord) {
        cancel()
        conversationID = record.id
        title = record.title
        history = record.sortedMessages.compactMap(\.llmMessage)
        contextTainted = true // unknown provenance of earlier tool output
        items = history.compactMap { message in
            switch message.role {
            case .user:
                return Item(role: .user, text: message.text, images: message.images.map(\.data))
            case .assistant:
                return message.text.isEmpty ? nil : Item(role: .assistant, text: message.text)
            case .tool:
                return nil
            }
        }
    }

    func send(_ text: String, images: [LLMImage] = []) {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty || !images.isEmpty, !isRunning else { return }
        let profile: ProviderProfile
        do {
            profile = try AssistantRuntime.profile(for: .text)
        } catch {
            items.append(Item(role: .notice, text: error.localizedDescription))
            return
        }
        if !images.isEmpty, !profile.supportsVision {
            items.append(Item(role: .notice, text: String(localized: "\(profile.name) is not set up for images. Turn on “Supports images” for it, or pick a vision model.")))
            return
        }
        if title.isEmpty { title = trimmed.isEmpty ? String(localized: "Image") : trimmed }
        modelName = profile.displayModel
        let prompt = trimmed.isEmpty ? String(localized: "What is in this image?") : trimmed
        let userMessage = LLMMessage.user(prompt, images: images)
        items.append(Item(role: .user, text: trimmed, images: images.map(\.data)))
        draft = ""
        reasoning = ""
        plan = nil
        isRunning = true
        phase = .thinking

        let engine = AssistantRuntime.engine(for: profile)
        let systemPrompt = AssistantRuntime.systemPrompt(mode: .text, foreground: true)
        let window = ConversationWindow.trim(history, maxMessages: 40, maxCharacters: 60_000)
        let context = ToolInvocationContext(sessionID: conversationID.uuidString, isForeground: true, localeIdentifier: Locale.current.identifier)
        let tainted = contextTainted
        let conversationID = conversationID
        let title = title

        task = Task { [weak self] in
            let stream = ToolApprovals.$handler.withValue(InteractiveConfirmationHandler()) {
                engine.run(systemPrompt: systemPrompt, history: window, userMessage: userMessage, context: context, contextIsTainted: tainted)
            }
            do {
                for try await event in stream {
                    guard let self else { return }
                    switch event {
                    case .textDelta(let delta):
                        self.draft += delta
                        self.phase = .thinking
                    case .reasoningDelta(let delta):
                        self.reasoning += delta
                    case .toolStarted(let callID, _, let displayName):
                        self.flushDraft()
                        self.phase = .executingTool
                        self.items.append(Item(role: .tool, text: displayName, toolCallID: callID))
                    case .toolFinished(let record):
                        if let index = self.items.lastIndex(where: { $0.toolCallID == record.id }) {
                            self.items[index].toolStatus = record.status
                            self.items[index].text = record.summary
                        }
                    case .confirmationRequired:
                        self.phase = .awaitingConfirmation
                    case .planUpdated(let plan):
                        self.plan = plan
                    case .finished(let result):
                        self.draft = ""
                        if !result.finalText.isEmpty, !(self.items.last?.role == .assistant && self.items.last?.text == result.finalText) {
                            self.items.append(Item(role: .assistant, text: result.finalText))
                        } else if result.stopCause == .roundLimit {
                            self.items.append(Item(role: .notice, text: String(localized: "Stopped after reaching the step limit.")))
                        }
                        let newMessages = [userMessage] + result.newMessages
                        self.history += newMessages
                        self.contextTainted = result.contextIsTainted
                        PersistenceController.shared.append(newMessages, to: conversationID, title: title, mode: "text", modelName: profile.displayModel)
                        PersistenceController.shared.log(result.toolRecords, sessionID: conversationID.uuidString, source: "text")
                    case .modelRequestStarted, .usage:
                        break
                    }
                }
            } catch {
                guard let self else { return }
                self.flushDraft()
                self.history.append(userMessage)
                if case ProviderError.cancelled = error {
                    self.items.append(Item(role: .notice, text: String(localized: "Stopped.")))
                } else {
                    let message = (error as? LocalizedError)?.errorDescription ?? error.localizedDescription
                    self.items.append(Item(role: .notice, text: message))
                }
            }
            self?.isRunning = false
            self?.phase = .completed
            self?.reasoning = ""
        }
    }

    private func flushDraft() {
        let text = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        if !text.isEmpty { items.append(Item(role: .assistant, text: text)) }
        draft = ""
    }

    func cancel() {
        task?.cancel()
        task = nil
        if isRunning {
            ConfirmationCenter.shared.cancelAll()
        }
    }
}
