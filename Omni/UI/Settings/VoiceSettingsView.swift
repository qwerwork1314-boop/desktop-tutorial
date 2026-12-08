import AVFoundation
import OmniKit
import SwiftUI

struct VoiceSettingsView: View {
    @Environment(SettingsStore.self) private var settings
    @State private var previewSynth = AVSpeechSynthesizer()
    @State private var previewPlayer: AVAudioPlayer?
    @State private var previewTask: Task<Void, Never>?
    @State private var previewError: String?

    private static let recognitionLanguages: [(id: String, title: LocalizedStringKey)] = [
        ("en-US", "English (United States)"),
        ("zh-TW", "Chinese, Traditional (Taiwan)"),
        ("zh-HK", "Chinese, Traditional (Hong Kong)"),
    ]

    var body: some View {
        @Bindable var settings = settings
        Form {
            Section {
                Picker("Voice mode", selection: $settings.settings.voice.mode) {
                    ForEach(VoiceMode.allCases) { mode in Text(mode.title).tag(mode) }
                }
                .pickerStyle(.segmented)
            } footer: {
                Text(settings.settings.voice.mode == .universal
                     ? "Universal works with every text model: your speech is recognized by iOS, the model answers, and Omni speaks the reply."
                     : "Realtime streams audio to a speech-to-speech model for the most natural conversation. Needs a realtime-capable provider in Default models.")
            }

            Section("Listening") {
                Picker("Language", selection: $settings.settings.voice.recognitionLocale) {
                    ForEach(Self.recognitionLanguages, id: \.id) { language in
                        Text(language.title).tag(language.id)
                    }
                }
                Toggle("Prefer on-device recognition", isOn: $settings.settings.voice.preferOnDeviceRecognition)
                if !SpeechRecognizerService.supportsOnDevice(localeIdentifier: settings.settings.voice.recognitionLocale) {
                    Text("On-device recognition is not available for this language on this iPhone; Apple's server recognition is used.")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
                VStack(alignment: .leading) {
                    Text("End of turn after \(Int(settings.settings.voice.endOfTurnSilenceMs)) ms of silence")
                    Slider(value: $settings.settings.voice.endOfTurnSilenceMs, in: 500...2000, step: 100)
                }
                Toggle("Interrupt by speaking", isOn: $settings.settings.voice.bargeIn)
                Toggle("Keep listening after replies", isOn: $settings.settings.voice.continuousConversation)
                Toggle("Haptic feedback", isOn: $settings.settings.voice.feedbackTones)
            }

            Section {
                Picker("Speech engine", selection: $settings.settings.voice.speechEngine) {
                    ForEach(SpeechEngine.allCases) { engine in Text(engine.title).tag(engine) }
                }
                voicePicker("English voice", language: "en-US", selection: $settings.settings.voice.englishVoiceIdentifier)
                voicePicker("Chinese voice", language: "zh-TW", selection: $settings.settings.voice.chineseVoiceIdentifier)
                VStack(alignment: .leading) {
                    Text("Speaking rate")
                    Slider(value: $settings.settings.voice.speechRate, in: 0.7...1.4, step: 0.05)
                }
                Button(settings.settings.voice.speechEngine == .provider ? "Test provider voice" : "Play sample") {
                    playSample()
                }
                .disabled(previewTask != nil)
                if let previewError {
                    Text(previewError).font(.footnote).foregroundStyle(.red)
                }
            } header: {
                Text("Speaking")
            } footer: {
                Text("Replies are spoken in American English by default; Chinese replies use the Chinese voice. Download higher-quality voices in iOS Settings › Accessibility › Spoken Content › Voices.")
            }
        }
        .navigationTitle("Voice")
        .onDisappear {
            previewTask?.cancel()
            previewPlayer?.stop()
            previewSynth.stopSpeaking(at: .immediate)
        }
    }

    private func voicePicker(_ title: LocalizedStringKey, language: String, selection: Binding<String?>) -> some View {
        let voices = AVSpeechSynthesisVoice.speechVoices()
            .filter { $0.language == language }
            .sorted { ($0.quality.rawValue, $0.name) > ($1.quality.rawValue, $1.name) }
        return Picker(title, selection: selection) {
            Text("Best available").tag(String?.none)
            ForEach(voices, id: \.identifier) { voice in
                Text("\(voice.name) · \(qualityName(voice.quality))").tag(String?.some(voice.identifier))
            }
        }
    }

    private func qualityName(_ quality: AVSpeechSynthesisVoiceQuality) -> String {
        switch quality {
        case .premium: String(localized: "Premium")
        case .enhanced: String(localized: "Enhanced")
        default: String(localized: "Default")
        }
    }

    private func playSample() {
        previewSynth.stopSpeaking(at: .immediate)
        let voice = settings.settings.voice
        let isChinese = voice.recognitionLocale.hasPrefix("zh")
        let text = isChinese ? "你好，我是 Omni。需要我幫你做什麼？" : "Hi, I'm Omni. What can I do for you?"
        previewError = nil
        previewPlayer?.stop()
        if voice.speechEngine == .provider {
            guard let profile = settings.profile(for: .speech), profile.kind == .miniMax else {
                previewError = String(localized: "For a MiniMax preview, choose a MiniMax profile as Speech output in Default models.")
                return
            }
            let credentials = settings.credentials(for: profile)
            previewTask = Task { @MainActor in
                defer { previewTask = nil }
                do {
                    let data = try await MiniMaxSpeechClient.synthesize(
                        text, voiceID: profile.voiceName, credentials: credentials,
                        timeout: profile.timeoutSeconds, baseURL: profile.baseURL
                    )
                    try Task.checkCancellation()
                    let player = try AVAudioPlayer(data: data, fileTypeHint: AVFileType.mp3.rawValue)
                    previewPlayer = player
                    if !player.play() {
                        previewError = String(localized: "Could not start the MiniMax voice preview.")
                    }
                } catch {
                    guard !Task.isCancelled else { return }
                    previewError = error.localizedDescription
                }
            }
            return
        }
        let utterance = AVSpeechUtterance(string: text)
        let identifier = isChinese ? voice.chineseVoiceIdentifier : voice.englishVoiceIdentifier
        utterance.voice = identifier.flatMap(AVSpeechSynthesisVoice.init(identifier:)) ?? SpeechOutput.bestVoice(language: isChinese ? "zh-TW" : "en-US")
        utterance.rate = Float(Double(AVSpeechUtteranceDefaultSpeechRate) * voice.speechRate)
        previewSynth.speak(utterance)
    }
}

struct IslandSettingsView: View {
    @Environment(SettingsStore.self) private var settings
    @Environment(AssistantCoordinator.self) private var coordinator
    @State private var demoRunning = false

    var body: some View {
        @Bindable var settings = settings
        Form {
            Section {
                IslandPreview(theme: settings.settings.island.theme, showModel: settings.settings.island.showModelName)
                    .listRowInsets(EdgeInsets())
                    .listRowBackground(Color.black)
            }
            Section("Style") {
                Picker("Theme", selection: $settings.settings.island.theme) {
                    ForEach(OmniTheme.allCases) { theme in
                        Text(theme.displayName).tag(theme)
                    }
                }
                Toggle("Show what you said and Omni's reply", isOn: $settings.settings.island.showTranscript)
                Toggle("Show model name", isOn: $settings.settings.island.showModelName)
                Stepper(value: $settings.settings.island.lingerSeconds, in: 2...15) {
                    LabeledContent("Keep result visible", value: "\(Int(settings.settings.island.lingerSeconds)) s")
                }
            }
            Section {
                Button {
                    Task { await runDemo() }
                } label: {
                    Label(demoRunning ? "Running preview…" : "Preview on this iPhone", systemImage: "play.circle")
                }
                .disabled(demoRunning || coordinator.voice.isActive)
            } footer: {
                Text("Starts a short demo Live Activity that steps through Omni's states. Long-press it in the Dynamic Island to see the expanded view. iOS decides when the island expands; apps cannot force it open.")
            }
        }
        .navigationTitle("Dynamic Island")
    }

    private func runDemo() async {
        demoRunning = true
        defer { demoRunning = false }
        let controller = coordinator.liveActivity
        guard await controller.start(sessionID: "preview", modelName: String(localized: "Preview"), micActive: true, preferences: settings.liveActivityPreferences) else { return }
        let steps: [(AssistantPhase, String, String?)] = [
            (.listening, String(localized: "Listening…"), nil),
            (.thinking, String(localized: "“Set a timer for 10 minutes”"), nil),
            (.executingTool, String(localized: "Timer"), String(localized: "Timer")),
            (.speaking, String(localized: "Your 10-minute timer is running."), nil),
        ]
        for step in steps {
            controller.update {
                $0.phase = step.0
                $0.detail = step.1
                $0.toolName = step.2
                $0.micActive = step.0 == .listening
                $0.levels = (0..<12).map { _ in Double.random(in: 0.2...0.9) }
            }
            try? await Task.sleep(for: .seconds(2.5))
        }
        await controller.finish(phase: .completed, detail: String(localized: "Done"), lingerSeconds: 3)
    }
}

/// Static, in-app illustration of the Dynamic Island presentations.
struct IslandPreview: View {
    var theme: OmniTheme
    var showModel: Bool

    var body: some View {
        VStack(spacing: 18) {
            HStack(spacing: 0) {
                OmniOrbGlyph(theme: theme, phase: .listening, showsSymbol: false).frame(width: 22, height: 22)
                Spacer()
                WaveformBarsGlyph(levels: [0.3, 0.7, 0.5, 0.9, 0.4, 0.6], theme: theme, active: true)
                    .frame(width: 30, height: 16)
            }
            .padding(.horizontal, 14)
            .frame(width: 210, height: 36)
            .background(Capsule().fill(.black))
            .overlay(Capsule().strokeBorder(.white.opacity(0.08)))

            VStack(alignment: .leading, spacing: 10) {
                HStack {
                    OmniOrbGlyph(theme: theme, phase: .speaking, showsSymbol: false).frame(width: 34, height: 34)
                    if showModel {
                        Text("Omni").font(.subheadline.weight(.semibold)).foregroundStyle(.white)
                    }
                    Spacer()
                    Image(systemName: "mic.fill").foregroundStyle(.orange)
                }
                Text(AssistantPhase.speaking.title)
                    .font(.headline)
                    .foregroundStyle(theme.tint(for: .speaking))
                WaveformBarsGlyph(levels: [0.2, 0.5, 0.8, 0.6, 0.9, 0.4, 0.7, 0.3, 0.6, 0.8, 0.5, 0.3], theme: theme, active: true)
                    .frame(height: 22)
            }
            .padding(18)
            .frame(width: 340)
            .background(RoundedRectangle(cornerRadius: 40, style: .continuous).fill(.black))
            .overlay(RoundedRectangle(cornerRadius: 40, style: .continuous).strokeBorder(.white.opacity(0.08)))
        }
        .padding(.vertical, 24)
        .frame(maxWidth: .infinity)
        .background(Color.black)
    }
}
