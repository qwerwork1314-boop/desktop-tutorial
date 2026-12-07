import Foundation
import Security
import OmniKit

/// Stores API keys and secret header values in the iOS Keychain.
///
/// Items use `kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly`: they are
/// available to background App Intents after the first unlock, never leave
/// the device and are not included in backups.
struct KeychainStore: Sendable {
    let service: String

    init(service: String = (Bundle.main.bundleIdentifier ?? "Omni") + ".providers") {
        self.service = service
    }

    enum KeychainError: LocalizedError {
        case unexpectedStatus(OSStatus)

        var errorDescription: String? {
            switch self {
            case .unexpectedStatus(let status):
                let message = SecCopyErrorMessageString(status, nil) as String? ?? "OSStatus \(status)"
                return "Keychain error: \(message)"
            }
        }
    }

    private func baseQuery(_ account: String) -> [String: Any] {
        [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ]
    }

    func string(for account: String) -> String? {
        var query = baseQuery(account)
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne
        var item: CFTypeRef?
        guard SecItemCopyMatching(query as CFDictionary, &item) == errSecSuccess, let data = item as? Data else { return nil }
        return String(data: data, encoding: .utf8)
    }

    func set(_ value: String?, for account: String) throws {
        guard let value, !value.isEmpty else {
            try remove(account)
            return
        }
        let data = Data(value.utf8)
        let attributes: [String: Any] = [
            kSecValueData as String: data,
            kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
        ]
        let status = SecItemUpdate(baseQuery(account) as CFDictionary, attributes as CFDictionary)
        if status == errSecItemNotFound {
            var add = baseQuery(account)
            add.merge(attributes) { $1 }
            let addStatus = SecItemAdd(add as CFDictionary, nil)
            guard addStatus == errSecSuccess else { throw KeychainError.unexpectedStatus(addStatus) }
        } else if status != errSecSuccess {
            throw KeychainError.unexpectedStatus(status)
        }
    }

    func remove(_ account: String) throws {
        let status = SecItemDelete(baseQuery(account) as CFDictionary)
        guard status == errSecSuccess || status == errSecItemNotFound else { throw KeychainError.unexpectedStatus(status) }
    }

    func removeAll() throws {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
        ]
        let status = SecItemDelete(query as CFDictionary)
        guard status == errSecSuccess || status == errSecItemNotFound else { throw KeychainError.unexpectedStatus(status) }
    }

    // MARK: Provider secrets

    static func apiKeyAccount(_ profileID: UUID) -> String { "provider.\(profileID.uuidString).apiKey" }
    static func headerAccount(_ profileID: UUID, _ headerName: String) -> String {
        "provider.\(profileID.uuidString).header.\(headerName.lowercased())"
    }

    func credentials(for profile: ProviderProfile) -> ProviderCredentials {
        var secrets: [String: String] = [:]
        for header in profile.headers where header.isSecret {
            if let value = string(for: Self.headerAccount(profile.id, header.name)) {
                secrets[header.name] = value
            }
        }
        return ProviderCredentials(apiKey: string(for: Self.apiKeyAccount(profile.id)), secretHeaderValues: secrets)
    }

    func hasAPIKey(_ profileID: UUID) -> Bool {
        !(string(for: Self.apiKeyAccount(profileID)) ?? "").isEmpty
    }

    func removeSecrets(for profile: ProviderProfile) {
        try? remove(Self.apiKeyAccount(profile.id))
        for header in profile.headers {
            try? remove(Self.headerAccount(profile.id, header.name))
        }
    }
}
