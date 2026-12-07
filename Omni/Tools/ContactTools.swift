import Contacts
import Foundation
import OmniKit

/// Contact lookup used by the contacts, call and message tools.
enum ContactsAccess {
    static let store = CNContactStore()

    static func ensureAuthorized() async throws {
        switch CNContactStore.authorizationStatus(for: .contacts) {
        case .authorized, .limited:
            return
        case .notDetermined:
            guard try await store.requestAccess(for: .contacts) else { throw ToolFailure("Contacts access was not granted.") }
        default:
            throw ToolFailure("Omni has no access to Contacts. The user can allow it in Settings › Apps › Omni.")
        }
    }

    static func search(_ name: String, limit: Int = 5) async throws -> [CNContact] {
        try await ensureAuthorized()
        let keys: [CNKeyDescriptor] = [
            CNContactFormatter.descriptorForRequiredKeys(for: .fullName),
            CNContactPhoneNumbersKey as CNKeyDescriptor,
            CNContactEmailAddressesKey as CNKeyDescriptor,
            CNContactOrganizationNameKey as CNKeyDescriptor,
            CNContactNicknameKey as CNKeyDescriptor,
        ]
        let predicate = CNContact.predicateForContacts(matchingName: name)
        let matches = try store.unifiedContacts(matching: predicate, keysToFetch: keys)
        return Array(matches.prefix(limit))
    }

    static func describe(_ contact: CNContact) -> JSONValue {
        let name = CNContactFormatter.string(from: contact, style: .fullName) ?? contact.organizationName
        let phones: [JSONValue] = contact.phoneNumbers.map { labeled in
            let label = labeled.label.map { CNLabeledValue<CNPhoneNumber>.localizedString(forLabel: $0) } ?? ""
            return ["label": .string(label), "number": .string(labeled.value.stringValue)]
        }
        let emails: [JSONValue] = contact.emailAddresses.map { labeled in
            let label = labeled.label.map { CNLabeledValue<NSString>.localizedString(forLabel: $0) } ?? ""
            return ["label": .string(label), "address": .string(labeled.value as String)]
        }
        return ["name": .string(name), "phones": .array(phones), "emails": .array(emails)]
    }
}

struct FindContactTool: AgentTool {
    let spec = ToolSpec(
        name: "find_contact",
        description: "Looks up people in the user's contacts by name and returns their phone numbers and email addresses.",
        inputSchema: Schema.object(["name": Schema.string("Name or part of a name", maxLength: 100)], required: ["name"])
    )
    let displayName = String(localized: "Contacts")
    let risk: ToolRisk = .privacy

    func execute(arguments: JSONValue, context: ToolInvocationContext) async throws -> ToolOutcome {
        guard let name = arguments.string("name") else { throw ToolFailure("Missing name.") }
        let contacts = try await ContactsAccess.search(name)
        if contacts.isEmpty { return .success("No contact named “\(name)”", output: ["contacts": []]) }
        return .success("Found \(contacts.count) contacts", output: ["contacts": .array(contacts.map(ContactsAccess.describe))])
    }
}
