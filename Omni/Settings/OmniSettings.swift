import Foundation
import OmniKit

/// Which configured provider profile is used for each job. Each role is
/// independent, so voice, text and the Shortcuts agent can use different
/// vendors and models.
enum ModelRole: String, Codable, CaseIterable, Identifiable, Sendable {
    /// Text chat in the app.
    case text
    /// The text model behind Universal Voice Mode (speech → text model → speech).
    case voice
    /// Speech-to-speech realtime sessions (OpenAI Realtime protocol).
    case realtime
    /// Background requests from Shortcuts, Siri and Live Activity buttons.
    case shortcutAgent
    /// Optional remote text-to-speech endpoint (OpenAI-compatible /audio/speech).
    case speech

    var id: String { rawValue }

    var title: LocalizedStringResource {
        switch self {
        case .text: "Text chat"
        case .voice: "Voice conversation"
        case .realtime: "Realtime voice"
        case .shortcutAgent: "Shortcuts & Siri requests"
        case .speech: "Speech output"
        }
    }

    var footnote: LocalizedStringResource {
        switch self {
        case .text: "Used for typed conversations and image questions."
        case .voice: "Any text model works for voice: Omni transcribes your speech on device and speaks the reply."
        case .realtime: "Optional. Needs a provider that implements the OpenAI Realtime protocol."
        case .shortcutAgent: "Runs “Ask Omni” from Shortcuts, Siri and the Action Button without opening the app."
        case .speech: "Optional. Leave empty to use Apple's on-device voices."
        }
    }
}

enum VoiceMode: String, Codable, CaseIterable, Identifiable, Sendable {
    /// Apple speech recognition → any text model → speech synthesis.
    case universal
    /// Native speech-to-speech over a realtime WebSocket.
    case realtime

    var id: String { rawValue }
    var title: LocalizedStringResource {
        switch self {
        case .universal: "Universal"
        case .realtime: "Realtime"
        }
    }
}

enum SpeechEngine: String, Codable, CaseIterable, Identifiable, Sendable {
    case system
    case provider

    var id: String { rawValue }
    var title: LocalizedStringResource {
        switch self {
        case .system: "Apple voices (on device)"
        case .provider: "Provider voice (network)"
        }
    }
}

struct VoiceSettings: Codable, Hashable, Sendable {
    var mode: VoiceMode = .universal
    /// Speech recognition language. American English by default.
    var recognitionLocale: String = "en-US"
    var preferOnDeviceRecognition: Bool = true
    var speechEngine: SpeechEngine = .system
    /// AVSpeechSynthesisVoice identifier for English replies (nil = best available en-US voice).
    var englishVoiceIdentifier: String?
    /// AVSpeechSynthesisVoice identifier for Chinese replies (nil = best available zh-TW voice).
    var chineseVoiceIdentifier: String?
    /// Multiplier applied to the default speech rate (0.7 … 1.4).
    var speechRate: Double = 1.0
    /// How long a pause ends your turn, in milliseconds.
    var endOfTurnSilenceMs: Double = 900
    /// Let you interrupt Omni by speaking while it talks.
    var bargeIn: Bool = false
    /// Keep listening for a follow-up after Omni answers.
    var continuousConversation: Bool = true
    /// Play short start/stop sounds and haptics.
    var feedbackTones: Bool = true

    private enum CodingKeys: String, CodingKey {
        case mode, recognitionLocale, preferOnDeviceRecognition, speechEngine
        case englishVoiceIdentifier, chineseVoiceIdentifier, speechRate, endOfTurnSilenceMs
        case bargeIn = "automaticBargeInOptIn"
        case continuousConversation, feedbackTones
    }
}

extension VoiceSettings {
    init(from decoder: Decoder) throws {
        self.init()
        let c = try decoder.container(keyedBy: CodingKeys.self)
        func read<T: Decodable>(_ key: CodingKeys, _ fallback: T) -> T {
            (try? c.decode(T.self, forKey: key)) ?? fallback
        }
        mode = read(.mode, mode)
        recognitionLocale = read(.recognitionLocale, recognitionLocale)
        preferOnDeviceRecognition = read(.preferOnDeviceRecognition, preferOnDeviceRecognition)
        speechEngine = read(.speechEngine, speechEngine)
        englishVoiceIdentifier = try? c.decodeIfPresent(String.self, forKey: .englishVoiceIdentifier)
        chineseVoiceIdentifier = try? c.decodeIfPresent(String.self, forKey: .chineseVoiceIdentifier)
        speechRate = read(.speechRate, speechRate)
        endOfTurnSilenceMs = read(.endOfTurnSilenceMs, endOfTurnSilenceMs)
        bargeIn = read(.bargeIn, bargeIn)
        continuousConversation = read(.continuousConversation, continuousConversation)
        feedbackTones = read(.feedbackTones, feedbackTones)
    }
}

struct IslandSettings: Codable, Hashable, Sendable {
    var theme: OmniTheme = .aurora
    var showTranscript: Bool = true
    var showModelName: Bool = true
    /// How long the final state stays visible before the activity is dismissed.
    var lingerSeconds: Double = 4
}

enum PrivacyConfirmation: String, Codable, CaseIterable, Identifiable, Sendable {
    /// Reading contacts, calendars or reminders runs without asking.
    case automatic
    /// Ask every time before personal data is read.
    case always

    var id: String { rawValue }
    var title: LocalizedStringResource {
        switch self {
        case .automatic: "Don't ask"
        case .always: "Ask every time"
        }
    }
}

struct PrivacySettings: Codable, Hashable, Sendable {
    var storeHistory: Bool = true
    /// 0 = keep until deleted.
    var retentionDays: Int = 30
    /// The microphone turns off after this many seconds without speech.
    var idleTimeoutSeconds: Double = 20
    /// Hard limit for one voice session.
    var maxSessionMinutes: Double = 15
    var personalDataConfirmation: PrivacyConfirmation = .automatic
    /// Store tool arguments (e.g. message text) in the task log.
    var logToolArguments: Bool = false
}

/// An app Omni may open by name. Only these URL schemes are allowed for the
/// `open_app` tool; the model cannot open arbitrary schemes.
struct AppLauncher: Codable, Hashable, Identifiable, Sendable {
    var id: UUID = UUID()
    var name: String
    /// URL that opens the app, e.g. "music://".
    var url: String
    var isEnabled: Bool = true

    var scheme: String? { URL(string: url)?.scheme?.lowercased() }

    /// URL schemes that are commonly registered by these apps. Third-party
    /// apps can change their schemes; the user can edit this list.
    static let defaults: [AppLauncher] = [
        AppLauncher(name: "Music", url: "music://"),
        AppLauncher(name: "Maps", url: "maps://"),
        AppLauncher(name: "Notes", url: "mobilenotes://"),
        AppLauncher(name: "Calendar", url: "calshow://"),
        AppLauncher(name: "Reminders", url: "x-apple-reminderkit://"),
        AppLauncher(name: "Photos", url: "photos-redirect://"),
        AppLauncher(name: "Podcasts", url: "podcasts://"),
        AppLauncher(name: "Books", url: "itms-books://"),
        AppLauncher(name: "YouTube", url: "youtube://"),
        AppLauncher(name: "Spotify", url: "spotify://"),
        AppLauncher(name: "Google Maps", url: "comgooglemaps://"),
        AppLauncher(name: "WhatsApp", url: "whatsapp://"),
        AppLauncher(name: "LINE", url: "line://"),
        AppLauncher(name: "Telegram", url: "tg://"),
        AppLauncher(name: "Instagram", url: "instagram://"),
        AppLauncher(name: "Slack", url: "slack://"),
        AppLauncher(name: "Zoom", url: "zoomus://"),
        AppLauncher(name: "Notion", url: "notion://"),
    ]
}

enum SearchEngine: String, Codable, CaseIterable, Identifiable, Sendable {
    case google, bing, duckDuckGo
    var id: String { rawValue }
    var title: String {
        switch self {
        case .google: "Google"
        case .bing: "Bing"
        case .duckDuckGo: "DuckDuckGo"
        }
    }
    func url(for query: String) -> URL? {
        var components: URLComponents
        switch self {
        case .google: components = URLComponents(string: "https://www.google.com/search")!
        case .bing: components = URLComponents(string: "https://www.bing.com/search")!
        case .duckDuckGo: components = URLComponents(string: "https://duckduckgo.com/")!
        }
        components.queryItems = [URLQueryItem(name: "q", value: query)]
        return components.url
    }
}

/// All user settings except secrets (which live in the Keychain).
struct OmniSettings: Codable, Hashable, Sendable {
    var profiles: [ProviderProfile] = []
    var roleAssignments: [String: UUID] = [:]
    var voice = VoiceSettings()
    var island = IslandSettings()
    var privacy = PrivacySettings()
    var customInstructions: String = ""
    var appLaunchers: [AppLauncher] = AppLauncher.defaults
    var shortcutTools: [ShortcutToolDefinition] = []
    /// Built-in tools the user switched off.
    var disabledTools: Set<String> = []
    /// Per-tool confirmation overrides.
    var toolPolicies: [String: ConfirmationPolicy] = [:]
    var searchEngine: SearchEngine = .google
    var hasCompletedSetup: Bool = false
    var schemaVersion: Int = 1

    init() {}

    // Tolerant decoding: new fields fall back to defaults so an app update
    // never wipes the user's configuration.
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let d = OmniSettings()
        profiles = (try? c.decodeIfPresent([ProviderProfile].self, forKey: .profiles)) ?? d.profiles
        roleAssignments = (try? c.decodeIfPresent([String: UUID].self, forKey: .roleAssignments)) ?? d.roleAssignments
        voice = (try? c.decodeIfPresent(VoiceSettings.self, forKey: .voice)) ?? d.voice
        island = (try? c.decodeIfPresent(IslandSettings.self, forKey: .island)) ?? d.island
        privacy = (try? c.decodeIfPresent(PrivacySettings.self, forKey: .privacy)) ?? d.privacy
        customInstructions = (try? c.decodeIfPresent(String.self, forKey: .customInstructions)) ?? d.customInstructions
        appLaunchers = (try? c.decodeIfPresent([AppLauncher].self, forKey: .appLaunchers)) ?? d.appLaunchers
        shortcutTools = (try? c.decodeIfPresent([ShortcutToolDefinition].self, forKey: .shortcutTools)) ?? d.shortcutTools
        disabledTools = (try? c.decodeIfPresent(Set<String>.self, forKey: .disabledTools)) ?? d.disabledTools
        toolPolicies = (try? c.decodeIfPresent([String: ConfirmationPolicy].self, forKey: .toolPolicies)) ?? d.toolPolicies
        searchEngine = (try? c.decodeIfPresent(SearchEngine.self, forKey: .searchEngine)) ?? d.searchEngine
        hasCompletedSetup = (try? c.decodeIfPresent(Bool.self, forKey: .hasCompletedSetup)) ?? d.hasCompletedSetup
        schemaVersion = (try? c.decodeIfPresent(Int.self, forKey: .schemaVersion)) ?? d.schemaVersion
    }

    func profile(for role: ModelRole) -> ProviderProfile? {
        if let id = roleAssignments[role.rawValue], let match = profiles.first(where: { $0.id == id }) {
            return match
        }
        // Sensible fallbacks: voice and Shortcuts use the text model unless set.
        switch role {
        case .voice, .shortcutAgent:
            if let id = roleAssignments[ModelRole.text.rawValue] {
                return profiles.first(where: { $0.id == id })
            }
            return profiles.first
        case .text:
            return profiles.first
        case .realtime:
            return nil
        case .speech:
            return nil
        }
    }
}
