import OmniKit
import SwiftUI

struct BuiltInToolsView: View {
    @Environment(SettingsStore.self) private var settings

    var body: some View {
        let tools = AssistantRuntime.builtInTools(settings: settings.settings)
        List {
            Section {
                ForEach(tools.indices, id: \.self) { index in
                    let tool = tools[index]
                    toolRow(tool)
                }
            } footer: {
                Text("Destructive and financial actions always ask first. “Automatic” asks for sensitive actions, and for any non-trivial action after Omni has read content from outside sources.")
            }
        }
        .navigationTitle("Device actions")
    }

    private func toolRow(_ tool: any AgentTool) -> some View {
        let name = tool.spec.name
        return VStack(alignment: .leading, spacing: 8) {
            Toggle(isOn: Binding(
                get: { !settings.settings.disabledTools.contains(name) },
                set: { enabled in
                    if enabled { settings.settings.disabledTools.remove(name) } else { settings.settings.disabledTools.insert(name) }
                }
            )) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(tool.displayName)
                    Text(tool.spec.description)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .lineLimit(3)
                }
            }
            HStack {
                Text(tool.risk.title)
                    .font(.caption2.weight(.semibold))
                    .padding(.horizontal, 6)
                    .padding(.vertical, 2)
                    .background(tool.risk.color.opacity(0.18), in: Capsule())
                if tool.executionContext == .foregroundOnly {
                    Text("Needs Omni open")
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                }
                Spacer()
                Picker("Confirmation", selection: Binding(
                    get: { settings.settings.toolPolicies[name] ?? .automatic },
                    set: { settings.settings.toolPolicies[name] = $0 == .automatic ? nil : $0 }
                )) {
                    ForEach(ConfirmationPolicy.allCases, id: \.self) { policy in
                        Text(policy.title).tag(policy)
                    }
                }
                .pickerStyle(.menu)
                .labelsHidden()
                .disabled(tool.risk >= .destructive)
            }
        }
        .padding(.vertical, 4)
    }
}

struct AppLaunchersView: View {
    @Environment(SettingsStore.self) private var settings
    @State private var newName = ""
    @State private var newURL = ""

    var body: some View {
        @Bindable var settings = settings
        List {
            Section {
                ForEach($settings.settings.appLaunchers) { $launcher in
                    Toggle(isOn: $launcher.isEnabled) {
                        VStack(alignment: .leading) {
                            Text(launcher.name)
                            Text(launcher.url).font(.caption.monospaced()).foregroundStyle(.secondary)
                        }
                    }
                }
                .onDelete { settings.settings.appLaunchers.remove(atOffsets: $0) }
            } footer: {
                Text("Omni can open only the apps listed here, by their URL scheme. App makers can change their schemes; if an app does not open, check its developer's documentation.")
            }
            Section("Add app") {
                TextField("Name", text: $newName)
                TextField("URL, e.g. myapp://", text: $newURL)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .keyboardType(.URL)
                Button("Add") {
                    let launcher = AppLauncher(name: newName.trimmingCharacters(in: .whitespaces), url: newURL.trimmingCharacters(in: .whitespaces))
                    settings.settings.appLaunchers.append(launcher)
                    newName = ""
                    newURL = ""
                }
                .disabled(!isValidNewLauncher)
            }
        }
        .navigationTitle("Apps")
    }

    private var isValidNewLauncher: Bool {
        guard !newName.trimmingCharacters(in: .whitespaces).isEmpty,
              let scheme = URL(string: newURL.trimmingCharacters(in: .whitespaces))?.scheme?.lowercased() else { return false }
        return !URLSafetyPolicy.blockedSchemes.contains(scheme) && scheme != "http" && scheme != "https"
    }
}

struct ShortcutToolsView: View {
    @Environment(SettingsStore.self) private var settings
    @State private var editing: ShortcutToolDefinition?

    var body: some View {
        List {
            Section {
                ForEach(settings.settings.shortcutTools) { definition in
                    Button {
                        editing = definition
                    } label: {
                        HStack {
                            VStack(alignment: .leading, spacing: 3) {
                                Text(definition.shortcutName).foregroundStyle(.primary)
                                Text(definition.toolName).font(.caption.monospaced()).foregroundStyle(.secondary)
                            }
                            Spacer()
                            if !definition.isEnabled {
                                Text("Off").foregroundStyle(.secondary)
                            }
                        }
                    }
                }
                .onDelete { settings.settings.shortcutTools.remove(atOffsets: $0) }
                Button {
                    editing = ShortcutToolDefinition(toolName: "", toolDescription: "", shortcutName: "")
                } label: {
                    Label("New Shortcut tool", systemImage: "plus")
                }
            } footer: {
                Text("Register Apple Shortcuts as actions Omni may run. Each one receives the model's input as JSON text and must end with “Stop and Output”. Only registered Shortcuts can run.")
            }
            Section("Templates") {
                ForEach(ShortcutTemplates.all) { template in
                    Button {
                        var definition = template.definition
                        definition.id = UUID()
                        editing = definition
                    } label: {
                        VStack(alignment: .leading, spacing: 4) {
                            Text(template.title).foregroundStyle(.primary)
                            Text(template.recipe).font(.caption).foregroundStyle(.secondary)
                        }
                    }
                }
            }
        }
        .navigationTitle("Shortcut tools")
        .sheet(item: $editing) { definition in
            NavigationStack { ShortcutToolEditorView(definition: definition) }
        }
    }
}

struct ShortcutToolEditorView: View {
    @Environment(SettingsStore.self) private var settings
    @Environment(\.dismiss) private var dismiss
    @State private var draft: ShortcutToolDefinition
    @State private var schemaText: String
    @State private var permissionsText: String
    @State private var validationKind: String
    @State private var validationText: String
    @State private var testInput = "{}"
    @State private var testResult: String?
    @State private var testing = false

    init(definition: ShortcutToolDefinition) {
        _draft = State(initialValue: definition)
        _schemaText = State(initialValue: definition.inputSchema.serialized(prettyPrinted: true))
        _permissionsText = State(initialValue: definition.permissions.joined(separator: ", "))
        switch definition.validation {
        case .none: _validationKind = State(initialValue: "none"); _validationText = State(initialValue: "")
        case .nonEmpty: _validationKind = State(initialValue: "nonEmpty"); _validationText = State(initialValue: "")
        case .contains(let text): _validationKind = State(initialValue: "contains"); _validationText = State(initialValue: text)
        case .regex(let text): _validationKind = State(initialValue: "regex"); _validationText = State(initialValue: text)
        case .jsonSchema(let schema): _validationKind = State(initialValue: "jsonSchema"); _validationText = State(initialValue: schema.serialized(prettyPrinted: true))
        }
    }

    private var parsedSchema: JSONValue? { try? JSONValue.parse(schemaText) }

    private var validation: ShortcutResultValidation {
        switch validationKind {
        case "nonEmpty": .nonEmpty
        case "contains": .contains(validationText)
        case "regex": .regex(validationText)
        case "jsonSchema": (try? JSONValue.parse(validationText)).map(ShortcutResultValidation.jsonSchema) ?? .nonEmpty
        default: .none
        }
    }

    private var assembled: ShortcutToolDefinition {
        var definition = draft
        definition.inputSchema = parsedSchema ?? .object([:])
        definition.permissions = permissionsText.split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
        definition.validation = validation
        return definition
    }

    private var problems: [String] {
        var errors = assembled.validationErrors(
            reservedNames: AssistantRuntime.builtInToolNames,
            otherToolNames: Set(settings.settings.shortcutTools.filter { $0.id != draft.id }.map(\.toolName))
        )
        if parsedSchema == nil { errors.append(String(localized: "The input schema is not valid JSON.")) }
        if validationKind == "jsonSchema", (try? JSONValue.parse(validationText)) == nil {
            errors.append(String(localized: "The result schema is not valid JSON."))
        }
        return errors
    }

    var body: some View {
        Form {
            Section {
                TextField("Shortcut name (exactly as in Shortcuts)", text: $draft.shortcutName)
                TextField("Tool identifier, e.g. set_wifi", text: $draft.toolName)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .font(.body.monospaced())
                TextField("What it does (shown to the model)", text: $draft.toolDescription, axis: .vertical)
                    .lineLimit(2...6)
                Toggle("Enabled", isOn: $draft.isEnabled)
            }
            Section {
                TextEditor(text: $schemaText)
                    .font(.footnote.monospaced())
                    .frame(minHeight: 140)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
            } header: {
                Text("Input schema (JSON Schema)")
            } footer: {
                Text("The model's input is validated against this schema before the Shortcut runs.")
            }
            Section("Safety") {
                Picker("Risk", selection: $draft.risk) {
                    ForEach(ToolRisk.allCases, id: \.self) { risk in Text(risk.title).tag(risk) }
                }
                Picker("Ask before running", selection: $draft.confirmation) {
                    ForEach(ConfirmationPolicy.allCases, id: \.self) { policy in Text(policy.title).tag(policy) }
                }
                .disabled(draft.risk >= .destructive)
                TextField("Permissions it uses (comma separated)", text: $permissionsText)
                Stepper(value: $draft.timeoutSeconds, in: 5...120, step: 5) {
                    LabeledContent("Timeout", value: "\(Int(draft.timeoutSeconds)) s")
                }
            }
            Section {
                Picker("Check result", selection: $validationKind) {
                    Text("Any result").tag("none")
                    Text("Not empty").tag("nonEmpty")
                    Text("Contains text").tag("contains")
                    Text("Matches pattern").tag("regex")
                    Text("JSON schema").tag("jsonSchema")
                }
                if validationKind != "none" && validationKind != "nonEmpty" {
                    TextField("Expected", text: $validationText, axis: .vertical)
                        .font(.footnote.monospaced())
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                }
            } header: {
                Text("Result validation")
            } footer: {
                Text("Omni reports success only when the Shortcut's output passes this check.")
            }
            Section {
                TextField("Test input (JSON)", text: $testInput)
                    .font(.footnote.monospaced())
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                Button {
                    Task { await runTest() }
                } label: {
                    HStack {
                        Text("Run test")
                        Spacer()
                        if testing { ProgressView() }
                    }
                }
                .disabled(!problems.isEmpty || testing)
                if let testResult {
                    Text(testResult).font(.footnote)
                }
            } header: {
                Text("Test")
            }
            if !problems.isEmpty {
                Section {
                    ForEach(problems, id: \.self) { Text($0).foregroundStyle(.orange).font(.footnote) }
                }
            }
        }
        .navigationTitle(draft.shortcutName.isEmpty ? String(localized: "Shortcut tool") : draft.shortcutName)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .cancellationAction) {
                Button("Cancel") { dismiss() }
            }
            ToolbarItem(placement: .confirmationAction) {
                Button("Save") {
                    let definition = assembled
                    if let index = settings.settings.shortcutTools.firstIndex(where: { $0.id == definition.id }) {
                        settings.settings.shortcutTools[index] = definition
                    } else {
                        settings.settings.shortcutTools.append(definition)
                    }
                    dismiss()
                }
                .disabled(!problems.isEmpty)
            }
        }
    }

    private func runTest() async {
        testing = true
        defer { testing = false }
        guard let input = try? JSONValue.parse(testInput) else {
            testResult = String(localized: "The test input is not valid JSON.")
            return
        }
        let violations = JSONSchemaValidator.validate(input, against: assembled.inputSchema)
        guard violations.isEmpty else {
            testResult = violations.map(\.description).joined(separator: "; ")
            return
        }
        let tool = ShortcutBridgeTool(definition: assembled, broker: AssistantRuntime.callbackBroker)
        do {
            let outcome = try await tool.execute(arguments: input, context: ToolInvocationContext(sessionID: "test", isForeground: true, localeIdentifier: "en_US"))
            testResult = "\(outcome.status.rawValue): \(outcome.summary)\n\(outcome.output.serialized())"
        } catch {
            testResult = error.localizedDescription
        }
    }
}
