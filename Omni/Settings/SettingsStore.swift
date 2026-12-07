import Foundation
import Observation
import OmniKit
import OSLog

/// Observable, persisted settings. Non-secret values are stored as JSON in
/// UserDefaults; secrets go to `KeychainStore`.
@MainActor
@Observable
final class SettingsStore {
    static let shared = SettingsStore()

    private static let storageKey = "omni.settings.v1"
    private let defaults: UserDefaults
    private let logger = Logger(subsystem: "Omni", category: "Settings")
    let keychain = KeychainStore()

    var settings: OmniSettings {
        didSet { persist() }
    }

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
        if let data = defaults.data(forKey: Self.storageKey),
           let decoded = try? JSONDecoder().decode(OmniSettings.self, from: data) {
            settings = decoded
        } else {
            settings = OmniSettings()
        }
    }

    private func persist() {
        do {
            let data = try JSONEncoder().encode(settings)
            defaults.set(data, forKey: Self.storageKey)
        } catch {
            logger.error("Could not save settings: \(error.localizedDescription, privacy: .public)")
        }
    }

    // MARK: Profiles

    func profile(id: UUID?) -> ProviderProfile? {
        guard let id else { return nil }
        return settings.profiles.first { $0.id == id }
    }

    func profile(for role: ModelRole) -> ProviderProfile? {
        settings.profile(for: role)
    }

    func assign(_ profileID: UUID?, to role: ModelRole) {
        if let profileID {
            settings.roleAssignments[role.rawValue] = profileID
        } else {
            settings.roleAssignments.removeValue(forKey: role.rawValue)
        }
    }

    func upsert(_ profile: ProviderProfile) {
        if let index = settings.profiles.firstIndex(where: { $0.id == profile.id }) {
            settings.profiles[index] = profile
        } else {
            settings.profiles.append(profile)
            if settings.roleAssignments[ModelRole.text.rawValue] == nil {
                settings.roleAssignments[ModelRole.text.rawValue] = profile.id
            }
        }
    }

    func deleteProfile(_ profile: ProviderProfile) {
        keychain.removeSecrets(for: profile)
        settings.profiles.removeAll { $0.id == profile.id }
        for (role, id) in settings.roleAssignments where id == profile.id {
            settings.roleAssignments.removeValue(forKey: role)
        }
    }

    func credentials(for profile: ProviderProfile) -> ProviderCredentials {
        keychain.credentials(for: profile)
    }

    /// Profile problems for display (empty when usable).
    func problems(for profile: ProviderProfile) -> [String] {
        profile.validationErrors(hasAPIKey: keychain.hasAPIKey(profile.id))
    }

    func isUsable(_ profile: ProviderProfile?) -> Bool {
        guard let profile else { return false }
        return problems(for: profile).isEmpty
    }

    // MARK: Derived configuration

    var liveActivityPreferences: LiveActivityController.Preferences {
        LiveActivityController.Preferences(
            theme: settings.island.theme,
            showTranscript: settings.island.showTranscript,
            showModelName: settings.island.showModelName
        )
    }

    var urlPolicy: URLSafetyPolicy {
        URLSafetyPolicy(allowedAppSchemes: Set(settings.appLaunchers.filter(\.isEnabled).compactMap(\.scheme)))
    }

    /// Erases settings, secrets, and returns to first-run state.
    func resetAll() {
        try? keychain.removeAll()
        settings = OmniSettings()
    }
}
