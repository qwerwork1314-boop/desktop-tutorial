import AlarmKit
import Foundation

/// Metadata attached to alarms and timers that Omni schedules with AlarmKit.
/// Shared with the widget extension, which renders the countdown Live Activity.
struct OmniAlarmMetadata: AlarmMetadata {
    var label: String
    var kind: Kind

    enum Kind: String, Codable, Hashable, Sendable {
        case alarm
        case timer
    }

    init(label: String, kind: Kind) {
        self.label = label
        self.kind = kind
    }
}
