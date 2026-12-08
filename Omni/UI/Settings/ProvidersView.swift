import OmniKit
import SwiftUI

struct ProvidersView: View {
    @Environment(SettingsStore.self) private var settings
    @State private var editing: ProviderProfile?

    var body: some View {
        List {
            if settings.settings.profiles.isEmpty {
                Section {
                    Text("Add the AI provider you have an API key for. Any text model can be used for voice; realtime voice needs an OpenAI-compatible realtime model.")
                        .foregroundStyle(.secondary)
                }
            }
            Section {
                ForEach(settings.settings.profiles) { profile in
                    Button {
                        editing = profile
                    } label: {
                        HStack {
                            VStack(alignment: .leading, spacing: 3) {
                                Text(profile.name).foregroundStyle(.primary)
                                Text("\(profile.kind.displayName) · \(profile.modelID.isEmpty ? String(localized: "no model") : profile.modelID)")
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                            Spacer()
                            let problems = settings.problems(for: profile)
                            Image(systemName: problems.isEmpty ? "checkmark.circle.fill" : "exclamationmark.triangle.fill")
                                .foregroundStyle(problems.isEmpty ? .green : .orange)
                        }
                    }
                }
                .onDelete { offsets in
                    for index in offsets { settings.deleteProfile(settings.settings.profiles[index]) }
                }
            }
            Section("Add provider") {
                ForEach(ProviderKind.allCases) { kind in
                    Button {
                        editing = ProviderProfile(name: kind.displayName, kind: kind, modelID: kind.suggestedModelIDs.first ?? "", maxOutputTokens: kind == .miniMax ? 4096 : 1024)
                    } label: {
                        Label(kind.displayName, systemImage: "plus.circle")
                    }
                }
            }
        }
        .navigationTitle("Models & providers")
        .sheet(item: $editing) { profile in
            NavigationStack {
                ProviderEditorView(profile: profile)
            }
        }
    }
}

struct ProviderEditorView: View {
    @Environment(SettingsStore.self) private var settings
    @Environment(\.dismiss) private var dismiss

    @State private var draft: ProviderProfile
    @State private var apiKey = ""
    @State private var hasStoredKey = false
    @State private var secretValues: [UUID: String] = [:]
    @State private var models: [ModelInfo] = []
    @State private var loadingModels = false
    @State private var modelError: String?
    @State private var testing = false
    @State private var testResult: String?
    @State private var testSucceeded = false
    @State private var showModelList = false

    init(profile: ProviderProfile) {
        _draft = State(initialValue: profile)
    }

    private var isNew: Bool { !settings.settings.profiles.contains { $0.id == draft.id } }

    var body: some View {
        Form {
            Section {
                TextField("Name", text: $draft.name)
                LabeledContent("Provider", value: draft.kind.displayName)
                TextField("Base URL", text: $draft.baseURL)
                    .keyboardType(.URL)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
            } footer: {
                if draft.kind == .ollama {
                    Text("Ollama runs on a computer in your network. Use its address, e.g. http://192.168.1.20:11434/v1, and start Ollama with OLLAMA_HOST=0.0.0.0.")
                } else if draft.kind == .customOpenAICompatible {
                    Text("Any server that implements the OpenAI Chat Completions API (gateways, LiteLLM, vLLM, LM Studio …). https is required except on your local network.")
                }
            }

            Section {
                SecureField(hasStoredKey ? String(localized: "Saved — enter to replace") : String(localized: "API key"), text: $apiKey)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                if let portal = draft.kind.apiKeyPortal {
                    Link("Get an API key", destination: portal)
                }
            } header: {
                Text("API key")
            } footer: {
                Text("Stored in the iOS Keychain on this device only. Not included in backups.")
            }

            Section {
                HStack {
                    TextField("Model ID", text: $draft.modelID)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                    if draft.kind == .miniMax {
                        Menu {
                            ForEach(draft.kind.suggestedModelIDs, id: \.self) { modelID in
                                Button(modelID) { draft.modelID = modelID }
                            }
                        } label: {
                            Image(systemName: "list.bullet.rectangle")
                        }
                        .accessibilityLabel(Text("MiniMax model suggestions"))
                    } else {
                        Button {
                            Task { await discoverModels() }
                        } label: {
                            if loadingModels { ProgressView() } else { Image(systemName: "list.bullet.rectangle") }
                        }
                        .accessibilityLabel(Text("Discover models"))
                    }
                }
                if let modelError {
                    Text(modelError).font(.footnote).foregroundStyle(.red)
                }
            } header: {
                Text("Model")
            } footer: {
                if draft.kind == .miniMax {
                    Text("Use Test connection to check your key and model. For voice, choose Universal mode; MiniMax is used for the reply, not for realtime audio.")
                } else {
                    Text("Enter the exact model ID from your provider, or tap the list button to load the models your key can use.")
                }
            }

            Section("Generation") {
                Picker("Reasoning effort", selection: $draft.reasoningEffort) {
                    ForEach(ReasoningEffort.allCases) { effort in
                        Text(effort.title).tag(effort)
                    }
                }
                Stepper(value: $draft.maxOutputTokens, in: 64...64_000, step: 256) {
                    LabeledContent("Max output tokens", value: "\(draft.maxOutputTokens)")
                }
                Toggle("Streaming", isOn: $draft.streaming)
                Stepper(value: $draft.timeoutSeconds, in: 10...300, step: 5) {
                    LabeledContent("Timeout", value: "\(Int(draft.timeoutSeconds)) s")
                }
                Toggle("Custom temperature", isOn: Binding(
                    get: { draft.temperature != nil },
                    set: { draft.temperature = $0 ? 0.7 : nil }
                ))
                if let temperature = draft.temperature {
                    Slider(value: Binding(get: { temperature }, set: { draft.temperature = $0 }), in: 0...2, step: 0.1) {
                        Text("Temperature")
                    }
                    Text(String(format: "%.1f", temperature)).font(.caption).foregroundStyle(.secondary)
                }
                Toggle("Supports images", isOn: $draft.supportsVision)
                Toggle("Supports tools (device actions)", isOn: $draft.supportsTools)
            }

            if draft.kind == .miniMax {
                Section("MiniMax speech") {
                    TextField("MiniMax voice ID", text: $draft.voiceName)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                }
            }
            if draft.kind.supportsRealtimeVoice || draft.kind.supportsSpeechEndpoint {
                Section {
                    TextField("Voice name", text: $draft.voiceName)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                    TextField("Transcription model (optional)", text: $draft.transcriptionModelID)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                    Picker("Realtime protocol", selection: $draft.realtimeProtocol) {
                        Text("Current (GA)").tag(RealtimeProtocolVersion.ga)
                        Text("Beta").tag(RealtimeProtocolVersion.beta)
                    }
                } header: {
                    Text("Realtime & speech")
                } footer: {
                    Text("Used when this profile is chosen for Realtime voice or Speech output. Use a voice name your provider documents.")
                }
            }

            Section {
                ForEach($draft.headers) { $header in
                    VStack(alignment: .leading, spacing: 6) {
                        TextField("Header name", text: $header.name)
                            .textInputAutocapitalization(.never)
                            .autocorrectionDisabled()
                        if header.isSecret {
                            SecureField("Secret value", text: Binding(
                                get: { secretValues[header.id] ?? "" },
                                set: { secretValues[header.id] = $0 }
                            ))
                        } else {
                            TextField("Value", text: $header.value)
                                .textInputAutocapitalization(.never)
                                .autocorrectionDisabled()
                        }
                        Toggle("Secret (store in Keychain)", isOn: $header.isSecret)
                            .font(.footnote)
                        if let problem = header.validationError {
                            Text(problem).font(.caption).foregroundStyle(.red)
                        }
                    }
                }
                .onDelete { draft.headers.remove(atOffsets: $0) }
                Button {
                    draft.headers.append(HTTPHeaderEntry(name: ""))
                } label: {
                    Label("Add header", systemImage: "plus")
                }
            } header: {
                Text("Custom headers")
            } footer: {
                Text("For API gateways, organization or project IDs. Authorization headers are managed by Omni.")
            }

            Section {
                optionalNumberField("Monthly budget (USD)", value: $draft.spending.monthlyBudgetUSD)
                optionalNumberField("Input price per 1M tokens (USD)", value: $draft.spending.inputPricePerMillionTokensUSD)
                optionalNumberField("Output price per 1M tokens (USD)", value: $draft.spending.outputPricePerMillionTokensUSD)
                optionalIntField("Max requests per day", value: $draft.spending.maxRequestsPerDay)
            } header: {
                Text("Spending limits")
            } footer: {
                Text("Enter your provider's current prices to estimate cost. A monthly budget needs prices to be enforced. Omni blocks requests once a limit is reached.")
            }

            Section {
                Button {
                    Task { await testConnection() }
                } label: {
                    HStack {
                        Text("Test connection")
                        Spacer()
                        if testing { ProgressView() }
                    }
                }
                .disabled(testing)
                if let testResult {
                    Label(testResult, systemImage: testSucceeded ? "checkmark.circle.fill" : "xmark.octagon.fill")
                        .foregroundStyle(testSucceeded ? .green : .red)
                        .font(.footnote)
                }
            } footer: {
                let problems = draft.validationErrors(hasAPIKey: hasStoredKey || !apiKey.isEmpty)
                if !problems.isEmpty {
                    Text(problems.joined(separator: "\n")).foregroundStyle(.orange)
                }
            }
        }
        .navigationTitle(isNew ? String(localized: "New provider") : draft.name)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .cancellationAction) {
                Button("Cancel") { dismiss() }
            }
            ToolbarItem(placement: .confirmationAction) {
                Button("Save") {
                    save()
                    dismiss()
                }
                .disabled(draft.name.trimmingCharacters(in: .whitespaces).isEmpty)
            }
        }
        .sheet(isPresented: $showModelList) {
            NavigationStack {
                List(models) { model in
                    Button {
                        draft.modelID = model.id
                        showModelList = false
                    } label: {
                        VStack(alignment: .leading) {
                            Text(model.id).foregroundStyle(.primary)
                            if let name = model.displayName, name != model.id {
                                Text(name).font(.caption).foregroundStyle(.secondary)
                            }
                        }
                    }
                }
                .navigationTitle("Available models")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) {
                        Button("Close") { showModelList = false }
                    }
                }
            }
        }
        .onAppear {
            hasStoredKey = settings.keychain.hasAPIKey(draft.id)
            for header in draft.headers where header.isSecret {
                secretValues[header.id] = settings.keychain.string(for: KeychainStore.headerAccount(draft.id, header.name)) ?? ""
            }
        }
    }

    private func optionalNumberField(_ title: LocalizedStringKey, value: Binding<Double?>) -> some View {
        LabeledContent(title) {
            TextField("Off", value: value, format: .number)
                .keyboardType(.decimalPad)
                .multilineTextAlignment(.trailing)
                .frame(maxWidth: 120)
        }
    }

    private func optionalIntField(_ title: LocalizedStringKey, value: Binding<Int?>) -> some View {
        LabeledContent(title) {
            TextField("Off", value: value, format: .number)
                .keyboardType(.numberPad)
                .multilineTextAlignment(.trailing)
                .frame(maxWidth: 120)
        }
    }

    private var currentCredentials: ProviderCredentials {
        var credentials = settings.credentials(for: draft)
        if !apiKey.isEmpty { credentials.apiKey = apiKey }
        for header in draft.headers where header.isSecret {
            if let value = secretValues[header.id], !value.isEmpty { credentials.secretHeaderValues[header.name] = value }
        }
        return credentials
    }

    private func discoverModels() async {
        loadingModels = true
        modelError = nil
        defer { loadingModels = false }
        do {
            let provider = ProviderFactory.make(profile: draft, credentials: currentCredentials)
            let list = try await provider.listModels()
            models = list.sorted { $0.id < $1.id }
            if models.isEmpty {
                modelError = String(localized: "The provider returned no models. Enter the model ID manually.")
            } else {
                showModelList = true
            }
        } catch {
            modelError = (error as? LocalizedError)?.errorDescription ?? error.localizedDescription
        }
    }

    private func testConnection() async {
        testing = true
        testResult = nil
        defer { testing = false }
        let provider = ProviderFactory.make(profile: draft, credentials: currentCredentials)
        let clock = ContinuousClock()
        let start = clock.now
        do {
            let request = LLMRequest(
                systemPrompt: "Reply with exactly: OK",
                messages: [.user("Connection test")],
                maxOutputTokens: max(64, min(draft.maxOutputTokens, draft.kind == .miniMax ? 2048 : 256)),
                reasoningEffort: draft.reasoningEffort,
                temperature: draft.temperature,
                stream: draft.streaming
            )
            let completion = try await provider.complete(request)
            let elapsed = clock.now - start
            let ms = Int(Double(elapsed.components.seconds) * 1000 + Double(elapsed.components.attoseconds) / 1e15)
            let reply = completion.text.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !reply.isEmpty else {
                testSucceeded = false
                testResult = String(localized: "The provider returned no reply. Check the model and increase Max output tokens if it ran out of tokens.")
                return
            }
            testSucceeded = true
            testResult = String(localized: "Connected in \(ms) ms (measured now). Reply: \(String(reply.prefix(60)))")
        } catch {
            testSucceeded = false
            testResult = (error as? LocalizedError)?.errorDescription ?? error.localizedDescription
        }
    }

    private func save() {
        draft.name = draft.name.trimmingCharacters(in: .whitespacesAndNewlines)
        draft.modelID = draft.modelID.trimmingCharacters(in: .whitespacesAndNewlines)
        draft.baseURL = draft.baseURL.trimmingCharacters(in: .whitespacesAndNewlines)
        if !apiKey.isEmpty {
            try? settings.keychain.set(apiKey.trimmingCharacters(in: .whitespacesAndNewlines), for: KeychainStore.apiKeyAccount(draft.id))
        }
        for header in draft.headers where header.isSecret {
            let value = secretValues[header.id] ?? ""
            try? settings.keychain.set(value, for: KeychainStore.headerAccount(draft.id, header.name))
        }
        draft.headers = draft.headers.filter { !$0.name.trimmingCharacters(in: .whitespaces).isEmpty }
        settings.upsert(draft)
    }
}

extension ReasoningEffort {
    var title: LocalizedStringResource {
        switch self {
        case .providerDefault: "Provider default"
        case .minimal: "Minimal"
        case .low: "Low"
        case .medium: "Medium"
        case .high: "High"
        }
    }
}
