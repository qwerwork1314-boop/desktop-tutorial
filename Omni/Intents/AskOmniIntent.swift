import AppIntents
import Foundation
import OmniKit
import UniformTypeIdentifiers

/// Path A — lightweight mode. Runs a short request in the background from
/// Shortcuts, Siri, Spotlight or the Action Button, shows progress in the
/// Dynamic Island and returns the answer to Shortcuts (which can speak it).
///
/// Actions that need Omni on screen (calls, messages, opening apps,
/// HomeKit, Shortcut tools) are not available here; the model is told so and
/// will suggest the voice session instead.
struct AskOmniIntent: AppIntent, LiveActivityIntent {
    static let title: LocalizedStringResource = "Ask Omni"
    static let description = IntentDescription(
        "Sends a request to your Omni assistant and returns its answer. Shows progress in the Dynamic Island.",
        categoryName: "Assistant"
    )
    static let supportedModes: IntentModes = .background

    @Parameter(title: "Request", requestValueDialog: "What should Omni do?")
    var request: String

    static var parameterSummary: some ParameterSummary {
        Summary("Ask Omni \(\.$request)")
    }

    init() {}

    init(request: String) {
        self.request = request
    }

    @MainActor
    func perform() async throws -> some IntentResult & ReturnsValue<String> & ProvidesDialog {
        let intent = self
        let confirmation = IntentConfirmationHandler { prompt in
            do {
                try await intent.requestConfirmation(dialog: IntentDialog(stringLiteral: prompt))
                return true
            } catch {
                return false
            }
        }
        let answer = try await ShortcutRequestRunner.run(request: request, images: [], confirmation: confirmation)
        return .result(value: answer, dialog: IntentDialog(stringLiteral: SpeechTextSanitizer.clean(answer)))
    }
}

/// Screenshot / image analysis: use after “Take Screenshot” (or any image)
/// in a Shortcut, e.g. assigned to the Action Button or Back Tap.
struct AnalyzeImageWithOmniIntent: AppIntent, LiveActivityIntent {
    static let title: LocalizedStringResource = "Analyze Image with Omni"
    static let description = IntentDescription(
        "Sends an image (such as a screenshot) and a question to your Omni vision model and returns the answer.",
        categoryName: "Assistant"
    )
    static let supportedModes: IntentModes = .background

    @Parameter(title: "Image", supportedContentTypes: [.image])
    var image: IntentFile

    @Parameter(title: "Question", default: "Describe what is on this screen and anything I should do next.")
    var question: String

    static var parameterSummary: some ParameterSummary {
        Summary("Ask Omni about \(\.$image)") {
            \.$question
        }
    }

    init() {}

    @MainActor
    func perform() async throws -> some IntentResult & ReturnsValue<String> & ProvidesDialog {
        guard let prepared = ImagePreparation.prepare(image.data) else {
            throw AssistantRuntime.RuntimeError.profileProblems("Omni", [String(localized: "The image could not be read.")])
        }
        let intent = self
        let confirmation = IntentConfirmationHandler { prompt in
            do {
                try await intent.requestConfirmation(dialog: IntentDialog(stringLiteral: prompt))
                return true
            } catch {
                return false
            }
        }
        let answer = try await ShortcutRequestRunner.run(request: question, images: [prepared], confirmation: confirmation)
        return .result(value: answer, dialog: IntentDialog(stringLiteral: SpeechTextSanitizer.clean(answer)))
    }
}
