import Foundation
import Observation
import OmniKit

/// Shows approval requests for sensitive actions (as a card in the voice or
/// text session, answerable by tap or by saying "yes" / "no") and waits for
/// the user's answer. Requests expire after `timeoutSeconds` as "declined".
@MainActor
@Observable
final class ConfirmationCenter {
    static let shared = ConfirmationCenter()

    private(set) var pending: ConfirmationRequest?
    private var continuation: CheckedContinuation<Bool, Never>?
    private var timeoutTask: Task<Void, Never>?
    let timeoutSeconds: Double = 60

    /// Called when a new request is shown (the voice session speaks it).
    var onRequest: ((ConfirmationRequest) -> Void)?

    func request(_ request: ConfirmationRequest) async -> Bool {
        resolve(false) // only one request at a time
        Haptics.warning()
        let id = request.id
        return await withTaskCancellationHandler {
            await withCheckedContinuation { (continuation: CheckedContinuation<Bool, Never>) in
                self.continuation = continuation
                self.pending = request
                self.onRequest?(request)
                self.timeoutTask = Task { [weak self] in
                    try? await Task.sleep(for: .seconds(self?.timeoutSeconds ?? 60))
                    guard !Task.isCancelled, let self, self.pending?.id == id else { return }
                    self.resolve(false)
                }
            }
        } onCancel: {
            Task { @MainActor in
                if ConfirmationCenter.shared.pending?.id == id { ConfirmationCenter.shared.resolve(false) }
            }
        }
    }

    func resolve(_ approved: Bool) {
        timeoutTask?.cancel()
        timeoutTask = nil
        let continuation = continuation
        self.continuation = nil
        pending = nil
        if approved { Haptics.success() }
        continuation?.resume(returning: approved)
    }

    func cancelAll() {
        resolve(false)
    }
}

/// Bridges the agent engine to the on-screen confirmation UI.
struct InteractiveConfirmationHandler: AgentConfirmationHandler {
    func confirm(_ request: ConfirmationRequest) async -> Bool {
        await ConfirmationCenter.shared.request(request)
    }
}

/// Lets a tool ask for an extra, situational approval (for example before
/// opening an unencrypted web page or unlocking a door), through whichever
/// handler the current run uses (on-screen card or Siri/Shortcuts prompt).
enum ToolApprovals {
    @TaskLocal static var handler: (any AgentConfirmationHandler)?

    static func confirm(toolName: String, displayName: String, prompt: String, risk: ToolRisk) async -> Bool {
        guard let handler else { return false }
        let request = ConfirmationRequest(
            toolCallID: "inline-\(UUID().uuidString)",
            toolName: toolName,
            displayName: displayName,
            prompt: prompt,
            risk: risk,
            reason: .riskLevel
        )
        return await handler.confirm(request)
    }
}

/// Enforces the user's spending limits and records token usage.
struct ProfileUsageGuard: AgentUsageGuard {
    let profile: ProviderProfile

    func beforeModelRequest() async throws {
        let decision = await MainActor.run { PersistenceController.shared.spendingDecision(for: profile) }
        if case .blocked(let message) = decision {
            throw ProviderError.spendingLimitReached(message)
        }
    }

    func record(usage: TokenUsage) async {
        await MainActor.run { PersistenceController.shared.recordUsage(usage, profile: profile) }
    }
}
