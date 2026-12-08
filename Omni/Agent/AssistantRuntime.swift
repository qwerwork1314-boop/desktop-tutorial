import Foundation
import OmniKit
import UIKit

/// Builds providers, tool registries and system prompts from the current
/// settings. Everything is rebuilt per request so changes apply immediately.
@MainActor
enum AssistantRuntime {
    static let callbackBroker = CallbackBroker()

    enum RuntimeError: LocalizedError {
        case noProfile(ModelRole)
        case profileProblems(String, [String])

        var errorDescription: String? {
            switch self {
            case .noProfile(let role):
                String(localized: "No model is set up for \(String(localized: role.title)). Add a provider in Settings › Models.")
            case .profileProblems(let name, let problems):
                "\(name): " + problems.joined(separator: " ")
            }
        }
    }

    static func profile(for role: ModelRole) throws -> ProviderProfile {
        let store = SettingsStore.shared
        guard let profile = store.profile(for: role) else { throw RuntimeError.noProfile(role) }
        let problems = store.problems(for: profile)
        guard problems.isEmpty else { throw RuntimeError.profileProblems(profile.name, problems) }
        return profile
    }

    static func provider(for profile: ProviderProfile) -> any LLMProvider {
        ProviderFactory.make(profile: profile, credentials: SettingsStore.shared.credentials(for: profile))
    }

    /// Names of all built-in tools (used to keep Shortcut tool names unique).
    static var builtInToolNames: Set<String> {
        Set(builtInTools(settings: OmniSettings()).map { $0.spec.name } + [TaskPlan.toolName])
    }

    static func builtInTools(settings: OmniSettings) -> [any AgentTool] {
        let policy = URLSafetyPolicy(allowedAppSchemes: Set(settings.appLaunchers.filter(\.isEnabled).compactMap(\.scheme)))
        var tools: [any AgentTool] = [
            DeviceStatusTool(),
            BrightnessTool(),
            OpenWebPageTool(policy: policy),
            WebSearchTool(engine: settings.searchEngine),
            OpenAppTool(launchers: settings.appLaunchers, policy: policy),
            CopyTextTool(),
            SetTimerTool(),
            SetAlarmTool(),
            ListAlarmsTool(),
            CancelAlarmTool(),
            CreateReminderTool(),
            ListRemindersTool(),
            CompleteReminderTool(),
            CreateEventTool(),
            ListEventsTool(),
            DeleteEventTool(),
            FindContactTool(),
            PlaceCallTool(),
            ComposeMessageTool(),
            ComposeEmailTool(),
            MusicControlTool(),
            PlayMusicTool(),
        ]
        #if OMNI_HOMEKIT
        tools += [ListHomeTool(), ControlAccessoryTool(), RunSceneTool()]
        #endif
        return tools
    }

    static func registry() -> ToolRegistry {
        let settings = SettingsStore.shared.settings
        var registry = ToolRegistry()
        for tool in builtInTools(settings: settings) where !settings.disabledTools.contains(tool.spec.name) {
            var policy = settings.toolPolicies[tool.spec.name]
            if policy == nil, tool.risk == .privacy, settings.privacy.personalDataConfirmation == .always {
                policy = .always
            }
            registry.register(tool, policy: policy)
        }
        let reserved = builtInToolNames
        var seen = Set<String>()
        for definition in settings.shortcutTools where definition.isEnabled {
            guard definition.validationErrors(reservedNames: reserved, otherToolNames: seen).isEmpty else { continue }
            seen.insert(definition.toolName)
            registry.register(ShortcutBridgeTool(definition: definition, broker: callbackBroker), policy: definition.effectiveConfirmation)
        }
        return registry
    }

    static var localeIdentifier: String {
        SettingsStore.shared.settings.voice.recognitionLocale
    }

    static func systemPrompt(mode: AssistantPromptBuilder.Mode, foreground: Bool) -> String {
        AssistantPromptBuilder.systemPrompt(
            mode: mode,
            now: .now,
            timeZone: .current,
            localeIdentifier: localeIdentifier,
            canUseForegroundActions: foreground,
            customInstructions: SettingsStore.shared.settings.customInstructions
        )
    }

    static func engine(
        for profile: ProviderProfile,
        confirmationHandler: any AgentConfirmationHandler = InteractiveConfirmationHandler(),
        configuration: AgentConfiguration = AgentConfiguration()
    ) -> AgentEngine {
        AgentEngine(
            provider: provider(for: profile),
            registry: registry(),
            configuration: configuration,
            confirmationHandler: confirmationHandler,
            usageGuard: ProfileUsageGuard(profile: profile)
        )
    }

    static var isForeground: Bool {
        UIApplication.shared.applicationState == .active
    }
}
