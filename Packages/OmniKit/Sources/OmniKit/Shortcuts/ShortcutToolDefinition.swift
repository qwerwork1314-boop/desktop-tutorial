import Foundation

/// An Apple Shortcut the user registered as an AI tool.
///
/// The model only ever chooses *which registered tool* to run and supplies
/// arguments validated against `inputSchema`; the Shortcut name, permissions
/// and confirmation policy come from the user's registration, never from the
/// model. Arguments are passed to the Shortcut as JSON text (“Shortcut Input”).
public struct ShortcutToolDefinition: Codable, Sendable, Hashable, Identifiable {
    public var id: UUID
    /// Tool identifier exposed to the model, e.g. `set_low_power_mode`.
    public var toolName: String
    /// Natural-language description the model reads to decide when to use it.
    public var toolDescription: String
    /// JSON Schema (object) for the arguments.
    public var inputSchema: JSONValue
    /// Exact name of the Shortcut in the Shortcuts app.
    public var shortcutName: String
    /// What the Shortcut can touch, shown to the user (e.g. “Changes system settings”).
    public var permissions: [String]
    public var risk: ToolRisk
    public var confirmation: ConfirmationPolicy
    public var validation: ShortcutResultValidation
    public var timeoutSeconds: Double
    public var isEnabled: Bool

    public init(
        id: UUID = UUID(),
        toolName: String,
        toolDescription: String,
        inputSchema: JSONValue = ["type": "object", "properties": [:], "additionalProperties": false],
        shortcutName: String,
        permissions: [String] = [],
        risk: ToolRisk = .sensitive,
        confirmation: ConfirmationPolicy = .automatic,
        validation: ShortcutResultValidation = .none,
        timeoutSeconds: Double = 30,
        isEnabled: Bool = true
    ) {
        self.id = id
        self.toolName = toolName
        self.toolDescription = toolDescription
        self.inputSchema = inputSchema
        self.shortcutName = shortcutName
        self.permissions = permissions
        self.risk = risk
        self.confirmation = confirmation
        self.validation = validation
        self.timeoutSeconds = timeoutSeconds
        self.isEnabled = isEnabled
    }

    public static let namePattern = "^[a-z][a-z0-9_]{2,47}$"

    public static func isValidToolName(_ name: String) -> Bool {
        name.range(of: namePattern, options: .regularExpression) != nil
    }

    /// Problems with this definition; `reservedNames` are built-in tool names.
    public func validationErrors(reservedNames: Set<String>, otherToolNames: Set<String> = []) -> [String] {
        var errors: [String] = []
        if !Self.isValidToolName(toolName) {
            errors.append("Tool identifier must be 3–48 characters: lowercase letters, digits and underscores, starting with a letter.")
        }
        if reservedNames.contains(toolName) { errors.append("“\(toolName)” is used by a built-in tool.") }
        if otherToolNames.contains(toolName) { errors.append("Another Shortcut tool already uses “\(toolName)”.") }
        let trimmedDescription = toolDescription.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmedDescription.count < 10 { errors.append("Describe what the Shortcut does in at least 10 characters.") }
        if trimmedDescription.count > 1000 { errors.append("Keep the description under 1000 characters.") }
        let trimmedShortcut = shortcutName.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmedShortcut.isEmpty { errors.append("Enter the Shortcut's exact name.") }
        if trimmedShortcut.count > 120 { errors.append("The Shortcut name is too long.") }
        if inputSchema["type"]?.stringValue != "object" { errors.append("The input schema must be a JSON object schema (\"type\": \"object\").") }
        if timeoutSeconds < 5 || timeoutSeconds > 120 { errors.append("Timeout must be between 5 and 120 seconds.") }
        if case .regex(let pattern) = validation, (try? NSRegularExpression(pattern: pattern)) == nil {
            errors.append("The result validation pattern is not a valid regular expression.")
        }
        return errors
    }

    public var spec: ToolSpec {
        ToolSpec(
            name: toolName,
            description: "\(toolDescription) (Runs the user's Apple Shortcut “\(shortcutName)”.)",
            inputSchema: inputSchema
        )
    }

    /// Effective policy: destructive/financial Shortcuts always confirm.
    public var effectiveConfirmation: ConfirmationPolicy {
        risk >= .destructive ? .always : confirmation
    }
}

/// How Omni checks a Shortcut's output before reporting success.
public enum ShortcutResultValidation: Codable, Sendable, Hashable {
    /// Any completion counts as success (the Shortcut returned via x-success).
    case none
    /// The Shortcut must output non-empty text.
    case nonEmpty
    /// The output must contain this text (case-insensitive).
    case contains(String)
    /// The output must match this regular expression.
    case regex(String)
    /// The output must be JSON matching this schema.
    case jsonSchema(JSONValue)

    public func validate(_ output: String) -> (ok: Bool, reason: String?) {
        let trimmed = output.trimmingCharacters(in: .whitespacesAndNewlines)
        switch self {
        case .none:
            return (true, nil)
        case .nonEmpty:
            return trimmed.isEmpty ? (false, "The Shortcut returned no output.") : (true, nil)
        case .contains(let needle):
            return trimmed.localizedCaseInsensitiveContains(needle) ? (true, nil) : (false, "The output did not contain “\(needle)”.")
        case .regex(let pattern):
            guard let regex = try? NSRegularExpression(pattern: pattern) else { return (false, "Invalid validation pattern.") }
            let range = NSRange(trimmed.startIndex..<trimmed.endIndex, in: trimmed)
            return regex.firstMatch(in: trimmed, range: range) != nil ? (true, nil) : (false, "The output did not match the expected pattern.")
        case .jsonSchema(let schema):
            guard let json = try? JSONValue.parse(trimmed) else { return (false, "The output was not valid JSON.") }
            let violations = JSONSchemaValidator.validate(json, against: schema)
            return violations.isEmpty ? (true, nil) : (false, "The output did not match the expected format: \(violations.first!.description)")
        }
    }
}
