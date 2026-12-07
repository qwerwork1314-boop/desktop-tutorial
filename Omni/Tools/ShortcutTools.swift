import Foundation
import OmniKit

/// Runs one of the user's registered Apple Shortcuts as a tool.
///
/// Only Shortcuts the user registered in Settings › Shortcut Tools are
/// exposed, each with its own description, input schema, risk level,
/// confirmation policy and result validation. The model's arguments are
/// validated against the schema by the agent engine, then passed to the
/// Shortcut as JSON text ("Shortcut Input" → "Get Dictionary from Input").
/// The result returns through a one-time x-callback-url token.
struct ShortcutBridgeTool: AgentTool {
    let definition: ShortcutToolDefinition
    let broker: CallbackBroker

    var spec: ToolSpec { definition.spec }
    var displayName: String { definition.shortcutName }
    var risk: ToolRisk { definition.risk }
    // Shortcuts opens in the foreground to run the shortcut.
    var executionContext: ToolExecutionContext { .foregroundOnly }
    // Shortcut output can contain text from anywhere (web pages, files).
    var producesUntrustedContent: Bool { true }
    // The bridge enforces the Shortcut's own timeout; leave a margin for the hand-off.
    var timeoutSeconds: Double? { definition.timeoutSeconds + 10 }

    func confirmationPrompt(for arguments: JSONValue) -> String {
        let input = arguments.serialized()
        let detail = input == "{}" ? "" : " with \(String(input.prefix(160)))"
        return "Run the Shortcut “\(definition.shortcutName)”\(detail)?"
    }

    func execute(arguments: JSONValue, context: ToolInvocationContext) async throws -> ToolOutcome {
        let token = await broker.issueToken()
        guard let url = XCallbackBridge.runShortcutURL(
            shortcutName: definition.shortcutName,
            inputText: arguments.serialized(),
            callbackScheme: "omni",
            token: token
        ) else {
            return .failure("Could not build the Shortcuts link.")
        }
        let opened = await URLOpener.open(url)
        guard opened else {
            await broker.retire(token)
            return .failure("The Shortcuts app could not be opened.")
        }
        // A callback that arrives before the waiter registers is buffered by the broker.
        let outcome = await broker.wait(for: token, timeout: definition.timeoutSeconds)
        switch outcome {
        case .none:
            return .failure("“\(definition.shortcutName)” did not report back within \(Int(definition.timeoutSeconds)) seconds. It may still be running; its result is unknown.")
        case .cancelled:
            return .failure("The Shortcut was cancelled.")
        case .error(let message):
            return .failure("The Shortcut failed: \(String(message.prefix(300)))")
        case .success(let result):
            let check = definition.validation.validate(result)
            guard check.ok else {
                return ToolOutcome(status: .failure, output: ["result": .string(String(result.prefix(2000)))],
                                   summary: check.reason ?? "The result did not pass validation.", verified: false)
            }
            let output: JSONValue = (try? JSONValue.parse(result)).flatMap { $0.objectValue != nil ? $0 : nil }
                ?? .object(["result": .string(String(result.prefix(4000)))])
            return ToolOutcome(status: .success, output: output, summary: "Ran “\(definition.shortcutName)”", verified: true)
        }
    }
}

/// Ready-made Shortcut tool templates for device settings that iOS only
/// exposes to automation through Shortcuts actions.
enum ShortcutTemplates {
    struct Template: Identifiable {
        let id: String
        let title: LocalizedStringResource
        let definition: ShortcutToolDefinition
        /// What the user builds in the Shortcuts app.
        let recipe: LocalizedStringResource
    }

    static let all: [Template] = [
        Template(
            id: "wifi", title: "Wi-Fi on/off",
            definition: ShortcutToolDefinition(
                toolName: "set_wifi",
                toolDescription: "Turns Wi-Fi on or off. Input: {\"on\": true|false}.",
                inputSchema: Schema.object(["on": Schema.boolean("Turn Wi-Fi on")], required: ["on"]),
                shortcutName: "Omni Wi-Fi", risk: .sensitive, validation: .nonEmpty),
            recipe: "Get Dictionary from Shortcut Input → Get Dictionary Value “on” → If value is true: Set Wi-Fi On, otherwise Set Wi-Fi Off → Text “done” → Stop and Output."),
        Template(
            id: "bluetooth", title: "Bluetooth on/off",
            definition: ShortcutToolDefinition(
                toolName: "set_bluetooth",
                toolDescription: "Turns Bluetooth on or off. Input: {\"on\": true|false}.",
                inputSchema: Schema.object(["on": Schema.boolean("Turn Bluetooth on")], required: ["on"]),
                shortcutName: "Omni Bluetooth", risk: .sensitive, validation: .nonEmpty),
            recipe: "Get Dictionary from Shortcut Input → Get Dictionary Value “on” → If true: Set Bluetooth On, otherwise Off → Text “done” → Stop and Output."),
        Template(
            id: "focus", title: "Focus",
            definition: ShortcutToolDefinition(
                toolName: "set_focus",
                toolDescription: "Turns a Focus mode (e.g. Do Not Disturb, Sleep, Work) on or off. Input: {\"focus\": name, \"on\": true|false}.",
                inputSchema: Schema.object(["focus": Schema.string("Focus name", maxLength: 60), "on": Schema.boolean("Turn on")], required: ["on"]),
                shortcutName: "Omni Focus", risk: .safe, validation: .nonEmpty),
            recipe: "Get Dictionary from Shortcut Input → If “on” is true: Set Focus (choose Do Not Disturb or use a Choose from Menu on “focus”) On, otherwise Off → Text “done” → Stop and Output."),
        Template(
            id: "lowpower", title: "Low Power Mode",
            definition: ShortcutToolDefinition(
                toolName: "set_low_power_mode",
                toolDescription: "Turns Low Power Mode on or off. Input: {\"on\": true|false}.",
                inputSchema: Schema.object(["on": Schema.boolean("Turn on")], required: ["on"]),
                shortcutName: "Omni Low Power", risk: .safe, validation: .nonEmpty),
            recipe: "Get Dictionary from Shortcut Input → If “on” is true: Set Low Power Mode On, otherwise Off → Text “done” → Stop and Output."),
        Template(
            id: "volume", title: "Volume",
            definition: ShortcutToolDefinition(
                toolName: "set_volume",
                toolDescription: "Sets the media volume in percent. Input: {\"percent\": 0-100}.",
                inputSchema: Schema.object(["percent": Schema.integer("Volume percent", minimum: 0, maximum: 100)], required: ["percent"]),
                shortcutName: "Omni Volume", risk: .safe, validation: .nonEmpty),
            recipe: "Get Dictionary from Shortcut Input → Get Dictionary Value “percent” → Calculate value ÷ 100 → Set Volume to result → Text “done” → Stop and Output."),
        Template(
            id: "vpn", title: "VPN connect/disconnect",
            definition: ShortcutToolDefinition(
                toolName: "set_vpn",
                toolDescription: "Connects or disconnects the configured VPN. Input: {\"connect\": true|false}.",
                inputSchema: Schema.object(["connect": Schema.boolean("Connect")], required: ["connect"]),
                shortcutName: "Omni VPN", risk: .sensitive, validation: .nonEmpty),
            recipe: "Get Dictionary from Shortcut Input → If “connect” is true: Set VPN (your VPN) Connect, otherwise Disconnect → Text “done” → Stop and Output."),
        Template(
            id: "screenshot", title: "Describe my screen",
            definition: ShortcutToolDefinition(
                toolName: "describe_screen_shortcut",
                toolDescription: "Takes a screenshot and returns text recognised on it (OCR). No input.",
                shortcutName: "Omni Screen Text", risk: .privacy, validation: .nonEmpty),
            recipe: "Take Screenshot → Extract Text from Image → Stop and Output the text. (To send the image itself to a vision model, use the “Analyze Image with Omni” action instead.)"),
    ]
}
