import Foundation
import MessageUI
import OmniKit
import UIKit

/// Presents the system Messages / Mail compose sheets. The user always taps
/// Send themselves; Omni only reports "sent" when the system says so.
@MainActor
final class ComposeCoordinator: NSObject, MFMessageComposeViewControllerDelegate, MFMailComposeViewControllerDelegate {
    static let shared = ComposeCoordinator()

    enum Result: Sendable {
        case sent, saved, cancelled, failed, unavailable
    }

    private var continuation: CheckedContinuation<Result, Never>?

    func composeMessage(recipients: [String], body: String) async -> Result {
        guard MFMessageComposeViewController.canSendText(), let presenter = ScreenAccess.topViewController else { return .unavailable }
        finish(.cancelled)
        let controller = MFMessageComposeViewController()
        controller.recipients = recipients
        controller.body = body
        controller.messageComposeDelegate = self
        return await withCheckedContinuation { continuation in
            self.continuation = continuation
            presenter.present(controller, animated: true)
        }
    }

    func composeMail(to: [String], subject: String, body: String) async -> Result {
        guard MFMailComposeViewController.canSendMail(), let presenter = ScreenAccess.topViewController else { return .unavailable }
        finish(.cancelled)
        let controller = MFMailComposeViewController()
        controller.setToRecipients(to)
        controller.setSubject(subject)
        controller.setMessageBody(body, isHTML: false)
        controller.mailComposeDelegate = self
        return await withCheckedContinuation { continuation in
            self.continuation = continuation
            presenter.present(controller, animated: true)
        }
    }

    private func finish(_ result: Result) {
        let continuation = continuation
        self.continuation = nil
        continuation?.resume(returning: result)
    }

    nonisolated func messageComposeViewController(_ controller: MFMessageComposeViewController, didFinishWith result: MessageComposeResult) {
        let mapped: Result = switch result {
        case .sent: .sent
        case .failed: .failed
        default: .cancelled
        }
        MainActor.assumeIsolated {
            controller.dismiss(animated: true)
            self.finish(mapped)
        }
    }

    nonisolated func mailComposeController(_ controller: MFMailComposeViewController, didFinishWith result: MFMailComposeResult, error: Error?) {
        let mapped: Result = switch result {
        case .sent: .sent
        case .saved: .saved
        case .failed: .failed
        default: .cancelled
        }
        MainActor.assumeIsolated {
            controller.dismiss(animated: true)
            self.finish(mapped)
        }
    }
}

/// Keeps only characters that belong in a dialable number.
enum PhoneNumbers {
    static func sanitize(_ raw: String) -> String? {
        var result = ""
        for (index, character) in raw.enumerated() {
            if character.isASCII, character.isNumber { result.append(character) }
            else if character == "+", index == 0 || result.isEmpty { result.append(character) }
            else if character == "*" || character == "#" { result.append(character) }
        }
        let digits = result.filter(\.isNumber).count
        return (3...20).contains(digits) ? result : nil
    }
}

struct PlaceCallTool: AgentTool {
    let spec = ToolSpec(
        name: "place_call",
        description: "Starts a phone or FaceTime call. Give a phone number (use find_contact first to get it) or an email for FaceTime. iOS asks the user to confirm before dialing.",
        inputSchema: Schema.object([
            "number": Schema.string("Phone number, or Apple ID email for FaceTime", maxLength: 120),
            "name": Schema.string("Who is being called (for the confirmation)", maxLength: 100),
            "kind": Schema.enumeration(["phone", "facetime_audio", "facetime_video"], "Call type, default phone"),
        ], required: ["number"])
    )
    let displayName = String(localized: "Call")
    let risk: ToolRisk = .sensitive
    let executionContext: ToolExecutionContext = .foregroundOnly

    func confirmationPrompt(for arguments: JSONValue) -> String {
        let target = [arguments.string("name"), arguments.string("number")].compactMap { $0 }.joined(separator: " · ")
        return "Call \(target)?"
    }

    func execute(arguments: JSONValue, context: ToolInvocationContext) async throws -> ToolOutcome {
        let raw = arguments.string("number") ?? ""
        let kind = arguments.string("kind") ?? "phone"
        let address: String
        if raw.contains("@"), kind != "phone" {
            guard raw.range(of: #"^[^@\s/:?#]+@[^@\s/:?#]+\.[A-Za-z]{2,}$"#, options: .regularExpression) != nil else {
                return .failure("That is not a valid email address.")
            }
            address = raw
        } else {
            guard let number = PhoneNumbers.sanitize(raw) else { return .failure("That is not a valid phone number.") }
            address = number
        }
        let scheme = switch kind {
        case "facetime_audio": "facetime-audio"
        case "facetime_video": "facetime"
        default: "tel"
        }
        guard let encoded = address.addingPercentEncoding(withAllowedCharacters: .alphanumerics.union(CharacterSet(charactersIn: "+@._-"))),
              let url = URL(string: "\(scheme):\(encoded)") else {
            return .failure("Could not build the call link.")
        }
        let opened = await URLOpener.open(url)
        return opened
            ? .handedOff("Calling \(arguments.string("name") ?? address). iOS asks the user to confirm.")
            : .failure("iOS could not start the call.")
    }
}

struct ComposeMessageTool: AgentTool {
    let spec = ToolSpec(
        name: "compose_message",
        description: "Opens a Messages draft (iMessage/SMS) with recipients and text. The user reviews it and taps Send. Use find_contact to get phone numbers.",
        inputSchema: Schema.object([
            "recipients": Schema.stringArray("Phone numbers or email addresses", maxItems: 10),
            "body": Schema.string("Message text", maxLength: 4000),
        ], required: ["recipients", "body"])
    )
    let displayName = String(localized: "Message")
    // The system sheet itself is the confirmation: nothing is sent until the user taps Send.
    let risk: ToolRisk = .privacy
    let executionContext: ToolExecutionContext = .foregroundOnly
    // Waits while the user edits the draft.
    let timeoutSeconds: Double? = 600

    func execute(arguments: JSONValue, context: ToolInvocationContext) async throws -> ToolOutcome {
        let recipients = (arguments["recipients"]?.arrayValue ?? []).compactMap(\.stringValue)
        let body = arguments["body"]?.stringValue ?? ""
        guard !recipients.isEmpty else { throw ToolFailure("No recipients.") }
        let result = await ComposeCoordinator.shared.composeMessage(recipients: recipients, body: body)
        switch result {
        case .sent: return .success("Message sent", output: ["recipients": .array(recipients.map { .string($0) })])
        case .cancelled, .saved: return .failure("The user closed the draft without sending.")
        case .failed: return .failure("Messages could not send the message.")
        case .unavailable:
            guard let first = recipients.first.flatMap(PhoneNumbers.sanitize),
                  let url = URL(string: "sms:\(first)") else { return .failure("This device cannot send messages.") }
            let opened = await URLOpener.open(url)
            return opened ? .handedOff("Opened Messages; the text could not be pre-filled.") : .failure("This device cannot send messages.")
        }
    }
}

struct ComposeEmailTool: AgentTool {
    let spec = ToolSpec(
        name: "compose_email",
        description: "Opens an email draft. The user reviews it and taps Send.",
        inputSchema: Schema.object([
            "to": Schema.stringArray("Email addresses", maxItems: 20),
            "subject": Schema.string("Subject", maxLength: 300),
            "body": Schema.string("Plain-text body", maxLength: 20000),
        ], required: ["to", "subject", "body"])
    )
    let displayName = String(localized: "Email")
    let risk: ToolRisk = .privacy
    let executionContext: ToolExecutionContext = .foregroundOnly
    // Waits while the user edits the draft.
    let timeoutSeconds: Double? = 600

    func execute(arguments: JSONValue, context: ToolInvocationContext) async throws -> ToolOutcome {
        let to = (arguments["to"]?.arrayValue ?? []).compactMap(\.stringValue)
        let subject = arguments["subject"]?.stringValue ?? ""
        let body = arguments["body"]?.stringValue ?? ""
        let result = await ComposeCoordinator.shared.composeMail(to: to, subject: subject, body: body)
        switch result {
        case .sent: return .success("Email sent")
        case .saved: return .handedOff("Saved as a draft in Mail.")
        case .cancelled: return .failure("The user closed the draft without sending.")
        case .failed: return .failure("Mail could not send the email.")
        case .unavailable:
            var components = URLComponents()
            components.scheme = "mailto"
            components.path = to.joined(separator: ",")
            components.queryItems = [URLQueryItem(name: "subject", value: subject), URLQueryItem(name: "body", value: body)]
            guard let url = components.url else { return .failure("No email account is set up.") }
            let opened = await URLOpener.open(url)
            return opened ? .handedOff("Opened the default mail app with the draft.") : .failure("No email app is available.")
        }
    }
}
