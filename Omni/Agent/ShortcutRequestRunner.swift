import Foundation
import OmniKit
import UIKit

/// Path A: answers a request from Shortcuts, Siri, Spotlight or the Action
/// Button without opening Omni. Progress is shown in a Live Activity.
@MainActor
enum ShortcutRequestRunner {
    static func run(request: String, images: [LLMImage], confirmation: any AgentConfirmationHandler) async throws -> String {
        PerformanceMonitor.shared.beginActivation(source: "shortcut")
        PerformanceMonitor.shared.mark(.intentReceived)
        let profile = try AssistantRuntime.profile(for: .shortcutAgent)
        if !images.isEmpty, !profile.supportsVision {
            throw AssistantRuntime.RuntimeError.profileProblems(profile.name, [String(localized: "This model is not set up for images.")])
        }

        let coordinator = AssistantCoordinator.shared
        let liveActivity = coordinator.liveActivity
        let ownsActivity = !coordinator.voice.isActive
        let sessionID = UUID()
        if ownsActivity {
            let started = await liveActivity.start(
                sessionID: sessionID.uuidString,
                modelName: profile.displayModel,
                micActive: false,
                preferences: SettingsStore.shared.liveActivityPreferences
            )
            if started { PerformanceMonitor.shared.mark(.liveActivityStarted) }
            let showTranscript = SettingsStore.shared.settings.island.showTranscript
            liveActivity.update {
                $0.phase = .thinking
                if showTranscript { $0.detail = String(request.prefix(90)) }
            }
        }

        let foreground = AssistantRuntime.isForeground
        var configuration = AgentConfiguration()
        configuration.maxModelRounds = 6
        let engine = AssistantRuntime.engine(for: profile, confirmationHandler: confirmation, configuration: configuration)
        let prompt = AssistantRuntime.systemPrompt(mode: .shortcut, foreground: foreground)
        let message = LLMMessage.user(request.isEmpty ? String(localized: "Describe this image.") : request, images: images)
        let context = ToolInvocationContext(sessionID: sessionID.uuidString, isForeground: foreground, localeIdentifier: AssistantRuntime.localeIdentifier)
        PerformanceMonitor.shared.mark(.requestSent)

        var result: AgentRunResult?
        do {
            let stream = ToolApprovals.$handler.withValue(confirmation) {
                engine.run(systemPrompt: prompt, history: [], userMessage: message, context: context)
            }
            for try await event in stream {
                switch event {
                case .textDelta:
                    PerformanceMonitor.shared.mark(.firstToken)
                case .toolStarted(_, _, let displayName):
                    if ownsActivity { liveActivity.update { $0.phase = .executingTool; $0.toolName = displayName } }
                case .toolFinished(let record):
                    if ownsActivity { liveActivity.update { $0.phase = .thinking; $0.toolName = nil; $0.detail = String(record.summary.prefix(90)) } }
                case .confirmationRequired:
                    if ownsActivity { liveActivity.update { $0.phase = .awaitingConfirmation } }
                case .planUpdated(let plan):
                    if ownsActivity {
                        liveActivity.update {
                            $0.stepCount = plan.steps.count
                            $0.stepIndex = min(plan.steps.count, plan.completedCount + 1)
                        }
                    }
                case .finished(let finished):
                    result = finished
                default:
                    break
                }
            }
        } catch {
            let message = (error as? LocalizedError)?.errorDescription ?? error.localizedDescription
            if ownsActivity { await liveActivity.finish(phase: .failed, detail: String(message.prefix(90))) }
            PerformanceMonitor.shared.finishCurrent()
            throw error
        }

        let answer = result?.finalText.isEmpty == false ? result!.finalText : String(localized: "Done.")
        if let result {
            PersistenceController.shared.append([message] + result.newMessages, to: sessionID, title: request.isEmpty ? String(localized: "Image") : request, mode: "shortcut", modelName: profile.displayModel)
            PersistenceController.shared.log(result.toolRecords, sessionID: sessionID.uuidString, source: "shortcut")
        }
        if ownsActivity {
            await liveActivity.finish(phase: .completed, detail: String(SpeechTextSanitizer.clean(answer).prefix(120)), lingerSeconds: max(4, SettingsStore.shared.settings.island.lingerSeconds))
        }
        PerformanceMonitor.shared.finishCurrent()
        return answer
    }
}

/// Asks for approval through the Siri / Shortcuts confirmation UI.
struct IntentConfirmationHandler: AgentConfirmationHandler {
    let ask: @Sendable (String) async -> Bool

    func confirm(_ request: ConfirmationRequest) async -> Bool {
        await ask(request.prompt)
    }
}

enum ImagePreparation {
    /// Downscales and re-encodes an image for model upload (max 1568 px, JPEG).
    static func prepare(_ data: Data, maxDimension: CGFloat = 1568) -> LLMImage? {
        guard let image = UIImage(data: data) else { return nil }
        let size = image.size
        let scale = min(1, maxDimension / max(size.width, size.height))
        let target = CGSize(width: (size.width * scale).rounded(), height: (size.height * scale).rounded())
        let format = UIGraphicsImageRendererFormat()
        format.scale = 1
        let rendered = UIGraphicsImageRenderer(size: target, format: format).image { _ in
            image.draw(in: CGRect(origin: .zero, size: target))
        }
        guard let jpeg = rendered.jpegData(compressionQuality: 0.82) else { return nil }
        return LLMImage(data: jpeg, mimeType: "image/jpeg")
    }
}
