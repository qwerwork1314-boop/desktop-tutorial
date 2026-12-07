import Foundation
import OmniKit
import UIKit

/// Errors thrown by device tools. Messages are written for the model, which
/// relays them to the user.
struct ToolFailure: LocalizedError {
    let message: String
    init(_ message: String) { self.message = message }
    var errorDescription: String? { message }
}

/// Small helpers for building JSON Schemas.
enum Schema {
    static func object(_ properties: [String: JSONValue], required: [String] = []) -> JSONValue {
        var schema: [String: JSONValue] = [
            "type": "object",
            "properties": .object(properties),
            "additionalProperties": false,
        ]
        if !required.isEmpty { schema["required"] = .array(required.map { .string($0) }) }
        return .object(schema)
    }

    static func string(_ description: String, maxLength: Int = 2000) -> JSONValue {
        ["type": "string", "description": .string(description), "maxLength": .number(Double(maxLength))]
    }

    static func integer(_ description: String, minimum: Int, maximum: Int) -> JSONValue {
        ["type": "integer", "description": .string(description), "minimum": .number(Double(minimum)), "maximum": .number(Double(maximum))]
    }

    static func number(_ description: String, minimum: Double, maximum: Double) -> JSONValue {
        ["type": "number", "description": .string(description), "minimum": .number(minimum), "maximum": .number(maximum)]
    }

    static func boolean(_ description: String) -> JSONValue {
        ["type": "boolean", "description": .string(description)]
    }

    static func enumeration(_ values: [String], _ description: String) -> JSONValue {
        ["type": "string", "enum": .array(values.map { .string($0) }), "description": .string(description)]
    }

    static func stringArray(_ description: String, maxItems: Int) -> JSONValue {
        ["type": "array", "items": ["type": "string", "maxLength": 200], "maxItems": .number(Double(maxItems)), "description": .string(description)]
    }

    static let dateTimeHint = "Local date-time in ISO 8601, e.g. 2026-03-14T09:30:00+08:00 (offset optional; without it the device time zone is used)."
}

/// Parses the ISO 8601 variants models typically produce.
enum ToolDates {
    static func parse(_ text: String?, timeZone: TimeZone = .current) -> Date? {
        guard let raw = text?.trimmingCharacters(in: .whitespacesAndNewlines), !raw.isEmpty else { return nil }
        let withOffset = ISO8601DateFormatter()
        withOffset.formatOptions = [.withInternetDateTime]
        if let date = withOffset.date(from: raw) { return date }
        withOffset.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let date = withOffset.date(from: raw) { return date }

        let local = DateFormatter()
        local.locale = Locale(identifier: "en_US_POSIX")
        local.timeZone = timeZone
        for format in ["yyyy-MM-dd'T'HH:mm:ss", "yyyy-MM-dd'T'HH:mm", "yyyy-MM-dd HH:mm:ss", "yyyy-MM-dd HH:mm", "yyyy-MM-dd"] {
            local.dateFormat = format
            if let date = local.date(from: raw) { return date }
        }
        return nil
    }

    static func isDateOnly(_ text: String?) -> Bool {
        guard let text else { return false }
        return text.trimmingCharacters(in: .whitespaces).count == 10
    }

    static func iso(_ date: Date, timeZone: TimeZone = .current) -> String {
        let formatter = ISO8601DateFormatter()
        formatter.timeZone = timeZone
        formatter.formatOptions = [.withInternetDateTime]
        return formatter.string(from: date)
    }

    static func spoken(_ date: Date) -> String {
        date.formatted(date: .abbreviated, time: .shortened)
    }
}

/// Opening URLs (must happen while Omni is in the foreground).
@MainActor
enum URLOpener {
    static func open(_ url: URL) async -> Bool {
        guard UIApplication.shared.applicationState != .background else { return false }
        return await UIApplication.shared.open(url)
    }

    static func canOpen(_ url: URL) -> Bool {
        UIApplication.shared.canOpenURL(url)
    }
}

extension JSONValue {
    func string(_ key: String) -> String? {
        guard let value = self[key]?.stringValue?.trimmingCharacters(in: .whitespacesAndNewlines), !value.isEmpty else { return nil }
        return value
    }

    func int(_ key: String) -> Int? { self[key]?.intValue }
    func double(_ key: String) -> Double? { self[key]?.doubleValue }
    func bool(_ key: String) -> Bool? { self[key]?.boolValue }
}
