import ActivityKit
import AlarmKit
import AVFoundation
import Contacts
import EventKit
import MediaPlayer
import OmniKit
import Speech
import SwiftData
import SwiftUI

struct PermissionsView: View {
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.openURL) private var openURL
    @State private var refreshToken = 0

    struct Row: Identifiable {
        let id: String
        let title: LocalizedStringKey
        let purpose: LocalizedStringKey
        let symbol: String
        let status: Status
        let request: (() async -> Void)?
    }

    enum Status {
        case granted, denied, notDetermined, limited
        var title: LocalizedStringKey {
            switch self {
            case .granted: "Allowed"
            case .denied: "Off"
            case .notDetermined: "Not asked"
            case .limited: "Limited"
            }
        }
        var color: Color {
            switch self {
            case .granted: .green
            case .limited: .yellow
            case .denied: .red
            case .notDetermined: .secondary
            }
        }
    }

    var body: some View {
        List {
            Section {
                ForEach(rows) { row in
                    HStack(spacing: 12) {
                        Image(systemName: row.symbol)
                            .frame(width: 28)
                            .foregroundStyle(Color.accentColor)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(row.title)
                            Text(row.purpose).font(.caption).foregroundStyle(.secondary)
                        }
                        Spacer()
                        if row.status == .notDetermined, let request = row.request {
                            Button("Allow") {
                                Task {
                                    await request()
                                    refreshToken += 1
                                }
                            }
                            .buttonStyle(.bordered)
                        } else {
                            Text(row.status.title).font(.caption.weight(.semibold)).foregroundStyle(row.status.color)
                        }
                    }
                }
            } footer: {
                Text("Omni asks for each permission the first time an action needs it. To change a permission you already answered, open iOS Settings.")
            }
            Section {
                Button("Open iOS Settings for Omni") {
                    if let url = URL(string: UIApplication.openSettingsURLString) { openURL(url) }
                }
            }
        }
        .id(refreshToken)
        .navigationTitle("Permissions")
        .onChange(of: scenePhase) { refreshToken += 1 }
    }

    private var rows: [Row] {
        var rows: [Row] = [
            Row(id: "mic", title: "Microphone", purpose: "Voice sessions", symbol: "mic.fill", status: microphoneStatus, request: { _ = await AVAudioApplication.requestRecordPermission() }),
            Row(id: "speech", title: "Speech recognition", purpose: "Universal voice mode", symbol: "waveform", status: speechStatus, request: { _ = await SpeechRecognizerService.requestAuthorization() }),
            Row(id: "live", title: "Live Activities", purpose: "Dynamic Island and Lock Screen", symbol: "capsule.fill", status: ActivityAuthorizationInfo().areActivitiesEnabled ? .granted : .denied, request: nil),
            Row(id: "alarms", title: "Alarms & timers", purpose: "Timers and alarms", symbol: "alarm.fill", status: alarmStatus, request: { _ = try? await AlarmManager.shared.requestAuthorization() }),
            Row(id: "reminders", title: "Reminders", purpose: "Create and read reminders", symbol: "checklist", status: eventStatus(.reminder), request: { _ = try? await EventKitPermission.store.requestFullAccessToReminders() }),
            Row(id: "calendars", title: "Calendars", purpose: "Create and read events", symbol: "calendar", status: eventStatus(.event), request: { _ = try? await EventKitPermission.store.requestFullAccessToEvents() }),
            Row(id: "contacts", title: "Contacts", purpose: "Find numbers and addresses", symbol: "person.crop.circle", status: contactsStatus, request: { _ = try? await CNContactStore().requestAccess(for: .contacts) }),
            Row(id: "music", title: "Media & Apple Music", purpose: "Play songs from your library", symbol: "music.note", status: musicStatus, request: {
                await withCheckedContinuation { continuation in MPMediaLibrary.requestAuthorization { _ in continuation.resume() } }
            }),
        ]
        #if OMNI_HOMEKIT
        rows.append(Row(id: "home", title: "Home", purpose: "Control accessories and scenes", symbol: "house.fill", status: .notDetermined, request: { _ = try? await HomeAccess.shared.homes() }))
        #endif
        return rows
    }

    private var microphoneStatus: Status {
        switch AVAudioApplication.shared.recordPermission {
        case .granted: .granted
        case .denied: .denied
        default: .notDetermined
        }
    }

    private var speechStatus: Status {
        switch SFSpeechRecognizer.authorizationStatus() {
        case .authorized: .granted
        case .notDetermined: .notDetermined
        default: .denied
        }
    }

    private var alarmStatus: Status {
        switch AlarmManager.shared.authorizationState {
        case .authorized: .granted
        case .notDetermined: .notDetermined
        default: .denied
        }
    }

    private func eventStatus(_ type: EKEntityType) -> Status {
        switch EKEventStore.authorizationStatus(for: type) {
        case .fullAccess: .granted
        case .writeOnly: .limited
        case .notDetermined: .notDetermined
        default: .denied
        }
    }

    private var contactsStatus: Status {
        switch CNContactStore.authorizationStatus(for: .contacts) {
        case .authorized: .granted
        case .limited: .limited
        case .notDetermined: .notDetermined
        default: .denied
        }
    }

    private var musicStatus: Status {
        switch MPMediaLibrary.authorizationStatus() {
        case .authorized: .granted
        case .notDetermined: .notDetermined
        default: .denied
        }
    }
}

enum EventKitPermission {
    static var store: EKEventStore { EventStoreAccess.shared.store }
}

struct PrivacySettingsView: View {
    @Environment(SettingsStore.self) private var settings
    @State private var confirmDeleteHistory = false
    @State private var confirmReset = false

    var body: some View {
        @Bindable var settings = settings
        Form {
            Section {
                Stepper(value: $settings.settings.privacy.idleTimeoutSeconds, in: 5...120, step: 5) {
                    LabeledContent("Mic off after silence", value: "\(Int(settings.settings.privacy.idleTimeoutSeconds)) s")
                }
                Stepper(value: $settings.settings.privacy.maxSessionMinutes, in: 1...60) {
                    LabeledContent("Longest voice session", value: "\(Int(settings.settings.privacy.maxSessionMinutes)) min")
                }
            } header: {
                Text("Microphone")
            } footer: {
                Text("The microphone runs only during a visible voice session (with the orange indicator) and turns off automatically. Omni never listens in the background or for a wake word.")
            }
            Section {
                Picker("Before reading personal data", selection: $settings.settings.privacy.personalDataConfirmation) {
                    ForEach(PrivacyConfirmation.allCases) { option in Text(option.title).tag(option) }
                }
            } footer: {
                Text("Calls, deleting events, unlocking doors and other sensitive actions always ask first.")
            }
            Section {
                Toggle("Save conversation history", isOn: $settings.settings.privacy.storeHistory)
                Picker("Keep history", selection: $settings.settings.privacy.retentionDays) {
                    Text("7 days").tag(7)
                    Text("30 days").tag(30)
                    Text("90 days").tag(90)
                    Text("Forever").tag(0)
                }
                Toggle("Log action details", isOn: $settings.settings.privacy.logToolArguments)
            } header: {
                Text("History")
            } footer: {
                Text("History stays on this iPhone. Your requests are sent only to the AI providers you configure.")
            }
            Section {
                Button("Delete all history", role: .destructive) { confirmDeleteHistory = true }
                Button("Delete usage statistics", role: .destructive) { PersistenceController.shared.deleteUsage() }
                Button("Reset Omni (settings and API keys)", role: .destructive) { confirmReset = true }
            }
        }
        .navigationTitle("Privacy")
        .confirmationDialog("Delete all conversations and the activity log?", isPresented: $confirmDeleteHistory, titleVisibility: .visible) {
            Button("Delete", role: .destructive) { PersistenceController.shared.deleteAllHistory() }
        }
        .confirmationDialog("Erase all settings and API keys?", isPresented: $confirmReset, titleVisibility: .visible) {
            Button("Reset", role: .destructive) { settings.resetAll() }
        }
    }
}

struct UsageView: View {
    @Environment(SettingsStore.self) private var settings
    @Query(sort: \UsageRecord.date, order: .reverse) private var records: [UsageRecord]

    var body: some View {
        let monthStart = Calendar.current.dateInterval(of: .month, for: .now)?.start ?? .now
        let dayStart = Calendar.current.startOfDay(for: .now)
        let profileIDs = Array(Set(records.map(\.profileID)))
        List {
            if records.isEmpty {
                ContentUnavailableView("No usage yet", systemImage: "chart.bar", description: Text("Token usage reported by your providers appears here."))
            }
            ForEach(profileIDs, id: \.self) { id in
                let all = records.filter { $0.profileID == id }
                let month = all.filter { $0.date >= monthStart }
                let today = all.filter { $0.date >= dayStart }
                let profile = settings.profile(id: id)
                Section(profile?.name ?? all.first?.profileName ?? "") {
                    stat("Requests today", "\(today.reduce(0) { $0 + $1.requests })", limit: profile?.spending.maxRequestsPerDay.map { "\($0)" })
                    stat("Requests this month", "\(month.reduce(0) { $0 + $1.requests })")
                    stat("Input tokens this month", month.reduce(0) { $0 + $1.inputTokens }.formatted())
                    stat("Output tokens this month", month.reduce(0) { $0 + $1.outputTokens }.formatted())
                    let costs = month.compactMap(\.estimatedCostUSD)
                    if !costs.isEmpty {
                        stat("Estimated cost this month", costs.reduce(0, +).formatted(.currency(code: "USD")),
                             limit: profile?.spending.monthlyBudgetUSD.map { $0.formatted(.currency(code: "USD")) })
                    }
                }
            }
        }
        .navigationTitle("API usage")
    }

    private func stat(_ title: LocalizedStringKey, _ value: String, limit: String? = nil) -> some View {
        LabeledContent(title) {
            if let limit {
                Text("\(value) / \(limit)").monospacedDigit()
            } else {
                Text(value).monospacedDigit()
            }
        }
    }
}

struct PerformanceView: View {
    @State private var monitor = PerformanceMonitor.shared

    var body: some View {
        List {
            Section {
                Text("These numbers are measured on this iPhone during your own activations. Cold start = Omni was not running; warm start = Omni was already in memory. Times include how long you took to start speaking.")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
            if let latency = monitor.medianResponseLatency() {
                Section("Conversation") {
                    LabeledContent("End of speech → first spoken word (median)", value: "\(Int(latency)) ms")
                }
            }
            ForEach([false, true], id: \.self) { cold in
                Section(cold ? "Cold start (\(monitor.sampleCount(coldStart: true)) samples)" : "Warm start (\(monitor.sampleCount(coldStart: false)) samples)") {
                    if monitor.sampleCount(coldStart: cold) == 0 {
                        Text("No measurements yet").foregroundStyle(.secondary)
                    } else {
                        ForEach(PerformanceMonitor.Milestone.allCases, id: \.self) { milestone in
                            if let value = monitor.median(milestone, coldStart: cold) {
                                LabeledContent {
                                    Text("\(Int(value)) ms").monospacedDigit()
                                } label: {
                                    Text(milestone.title)
                                }
                            }
                        }
                    }
                }
            }
            Section("Recent activations") {
                ForEach(monitor.history.prefix(15)) { measurement in
                    VStack(alignment: .leading, spacing: 2) {
                        Text("\(measurement.date.formatted(date: .abbreviated, time: .standard)) · \(measurement.source) · \(measurement.coldStart ? String(localized: "cold") : String(localized: "warm"))")
                            .font(.caption)
                        if let ms = measurement.value(.uiPresented) {
                            Text("Voice screen \(Int(ms)) ms").font(.caption2).foregroundStyle(.secondary)
                        }
                        if let ms = measurement.value(.firstMicBuffer) {
                            Text("Listening \(Int(ms)) ms").font(.caption2).foregroundStyle(.secondary)
                        }
                    }
                }
                if !monitor.history.isEmpty {
                    Button("Clear measurements", role: .destructive) { monitor.clear() }
                }
            }
        }
        .navigationTitle("Performance")
    }
}

struct AboutView: View {
    var body: some View {
        List {
            Section {
                LabeledContent("Version", value: Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "–")
                LabeledContent("Build", value: Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String ?? "–")
                LabeledContent("Core", value: OmniKitInfo.version)
                #if OMNI_SIDE_BUTTON
                LabeledContent("Variant", value: "Side Button (restricted entitlement)")
                #elseif OMNI_HOMEKIT
                LabeledContent("Variant", value: "HomeKit")
                #else
                LabeledContent("Variant", value: String(localized: "Standard (no HomeKit)"))
                #endif
            }
            Section("How Omni differs from Siri") {
                Text("Omni is a regular App Store-style app. It starts from the Action Button, controls, Shortcuts or Siri, shows its state in the Dynamic Island and acts through public iOS frameworks and your Shortcuts. It cannot listen for a wake word while closed, replace Siri's system interface, or change settings that iOS reserves for Siri and Shortcuts.")
                    .font(.footnote)
            }
            Section("Your data") {
                Text("Requests go directly from your iPhone to the AI providers you configure, using your own API keys. Omni has no server of its own.")
                    .font(.footnote)
            }
        }
        .navigationTitle("About")
    }
}
