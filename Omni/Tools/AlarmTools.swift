import AlarmKit
import Foundation
import OmniKit
import SwiftUI

/// Timers and alarms through AlarmKit. They ring even in Silent mode / Focus,
/// show a countdown in the Dynamic Island and appear on the Lock Screen.
/// AlarmKit only manages alarms created by Omni; alarms in Apple's Clock app
/// are not accessible to third-party apps.
enum AlarmAccess {
    static func ensureAuthorized() async throws {
        let manager = AlarmManager.shared
        switch manager.authorizationState {
        case .authorized:
            return
        case .denied:
            throw ToolFailure("Omni is not allowed to schedule alarms. The user can allow it in Settings › Apps › Omni.")
        case .notDetermined:
            let state = try await manager.requestAuthorization()
            guard state == .authorized else { throw ToolFailure("Alarm permission was not granted.") }
        @unknown default:
            throw ToolFailure("Alarm permission state is unknown.")
        }
    }

    static func attributes(title: String, kind: OmniAlarmMetadata.Kind) -> AlarmAttributes<OmniAlarmMetadata> {
        let alertTitle = LocalizedStringResource(stringLiteral: title)
        let alert: AlarmPresentation.Alert
        if #available(iOS 26.1, *) {
            alert = AlarmPresentation.Alert(title: alertTitle, secondaryButton: nil, secondaryButtonBehavior: nil)
        } else {
            // iOS 26.0 requires an explicit Stop button (the system provides one from 26.1).
            alert = AlarmPresentation.Alert(
                title: alertTitle,
                stopButton: AlarmButton(text: "Stop", textColor: .white, systemImageName: "stop.circle"),
                secondaryButton: nil,
                secondaryButtonBehavior: nil
            )
        }
        let presentation: AlarmPresentation
        if kind == .timer {
            presentation = AlarmPresentation(
                alert: alert,
                countdown: AlarmPresentation.Countdown(
                    title: LocalizedStringResource(stringLiteral: title),
                    pauseButton: AlarmButton(text: "Pause", textColor: .white, systemImageName: "pause.fill")
                ),
                paused: AlarmPresentation.Paused(
                    title: "Paused",
                    resumeButton: AlarmButton(text: "Resume", textColor: .white, systemImageName: "play.fill")
                )
            )
        } else {
            presentation = AlarmPresentation(alert: alert, countdown: nil, paused: nil)
        }
        return AlarmAttributes(
            presentation: presentation,
            metadata: OmniAlarmMetadata(label: title, kind: kind),
            tintColor: Color(red: 0.62, green: 0.36, blue: 1.0)
        )
    }

    static func describe(_ alarm: Alarm) -> JSONValue {
        var output: [String: JSONValue] = ["id": .string(alarm.id.uuidString)]
        switch alarm.state {
        case .scheduled: output["state"] = "scheduled"
        case .countdown: output["state"] = "counting_down"
        case .paused: output["state"] = "paused"
        case .alerting: output["state"] = "ringing"
        @unknown default: output["state"] = "unknown"
        }
        if let schedule = alarm.schedule {
            switch schedule {
            case .fixed(let date):
                output["time"] = .string(ToolDates.iso(date))
            case .relative(let relative):
                output["time"] = .string(String(format: "%02d:%02d", relative.time.hour, relative.time.minute))
                switch relative.repeats {
                case .never: output["repeats"] = "never"
                case .weekly(let days): output["repeats"] = .array(days.map { .string($0.rawValue) })
                @unknown default: break
                }
            @unknown default:
                break
            }
        }
        if let duration = alarm.countdownDuration?.preAlert {
            output["timer_seconds"] = .number(duration)
        }
        return .object(output)
    }
}

struct SetTimerTool: AgentTool {
    let spec = ToolSpec(
        name: "set_timer",
        description: "Starts a countdown timer that rings when done and shows in the Dynamic Island.",
        inputSchema: Schema.object([
            "seconds": Schema.integer("Duration in seconds", minimum: 1, maximum: 86_400),
            "label": Schema.string("Short label, e.g. Pasta", maxLength: 60),
        ], required: ["seconds"])
    )
    let displayName = String(localized: "Timer")
    let risk: ToolRisk = .safe

    func confirmationPrompt(for arguments: JSONValue) -> String {
        "Start a \(arguments.int("seconds") ?? 0)-second timer"
    }

    func execute(arguments: JSONValue, context: ToolInvocationContext) async throws -> ToolOutcome {
        guard let seconds = arguments.int("seconds") else { throw ToolFailure("Missing seconds.") }
        try await AlarmAccess.ensureAuthorized()
        let label = arguments.string("label") ?? String(localized: "Timer")
        let id = UUID()
        let configuration = AlarmManager.AlarmConfiguration<OmniAlarmMetadata>.timer(
            duration: TimeInterval(seconds),
            attributes: AlarmAccess.attributes(title: label, kind: .timer)
        )
        let alarm = try await AlarmManager.shared.schedule(id: id, configuration: configuration)
        let exists = (try? AlarmManager.shared.alarms.contains { $0.id == alarm.id }) ?? false
        let ends = Date.now.addingTimeInterval(TimeInterval(seconds))
        return ToolOutcome(
            status: exists ? .success : .failure,
            output: ["id": .string(id.uuidString), "label": .string(label), "ends_at": .string(ToolDates.iso(ends))],
            summary: exists ? "Timer “\(label)” set for \(Duration.seconds(seconds).formatted(.units(allowed: [.hours, .minutes, .seconds], width: .wide)))" : "Timer could not be verified",
            verified: exists
        )
    }
}

struct SetAlarmTool: AgentTool {
    let spec = ToolSpec(
        name: "set_alarm",
        description: "Sets an alarm. Use `time` for a one-time alarm at a specific date-time, or `hour`/`minute` with `weekdays` for a repeating alarm.",
        inputSchema: Schema.object([
            "time": Schema.string("One-time alarm. " + Schema.dateTimeHint, maxLength: 40),
            "hour": Schema.integer("Hour (0–23) for a repeating alarm", minimum: 0, maximum: 23),
            "minute": Schema.integer("Minute (0–59) for a repeating alarm", minimum: 0, maximum: 59),
            "weekdays": ["type": "array", "items": Schema.enumeration(["sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday"], "Day"), "maxItems": 7],
            "label": Schema.string("Short label", maxLength: 60),
        ])
    )
    let displayName = String(localized: "Alarm")
    let risk: ToolRisk = .safe

    func execute(arguments: JSONValue, context: ToolInvocationContext) async throws -> ToolOutcome {
        let schedule: Alarm.Schedule
        if let time = arguments.string("time") {
            guard let date = ToolDates.parse(time) else { throw ToolFailure("Could not read the time “\(time)”. Use ISO 8601.") }
            guard date > .now else { throw ToolFailure("That time is in the past.") }
            schedule = .fixed(date)
        } else if let hour = arguments.int("hour") {
            let minute = arguments.int("minute") ?? 0
            let days = (arguments["weekdays"]?.arrayValue ?? []).compactMap { $0.stringValue.flatMap(Locale.Weekday.init(rawValue:)) }
            let recurrence: Alarm.Schedule.Relative.Recurrence = days.isEmpty ? .never : .weekly(days)
            schedule = .relative(Alarm.Schedule.Relative(time: .init(hour: hour, minute: minute), repeats: recurrence))
        } else {
            throw ToolFailure("Provide either `time` or `hour` and `minute`.")
        }
        try await AlarmAccess.ensureAuthorized()
        let label = arguments.string("label") ?? String(localized: "Alarm")
        let id = UUID()
        let configuration = AlarmManager.AlarmConfiguration<OmniAlarmMetadata>.alarm(
            schedule: schedule,
            attributes: AlarmAccess.attributes(title: label, kind: .alarm)
        )
        let alarm = try await AlarmManager.shared.schedule(id: id, configuration: configuration)
        let stored = try? AlarmManager.shared.alarms.first { $0.id == alarm.id }
        guard let stored else { return .failure("The alarm could not be verified after scheduling.") }
        return .success("Alarm “\(label)” set", output: AlarmAccess.describe(stored))
    }
}

struct ListAlarmsTool: AgentTool {
    let spec = ToolSpec(
        name: "list_alarms",
        description: "Lists the alarms and timers Omni has set (not alarms from the Clock app).",
        inputSchema: Schema.object([:])
    )
    let displayName = String(localized: "Alarms")
    let risk: ToolRisk = .safe

    func execute(arguments: JSONValue, context: ToolInvocationContext) async throws -> ToolOutcome {
        let alarms = try AlarmManager.shared.alarms
        return .success("Found \(alarms.count) alarms and timers", output: ["alarms": .array(alarms.map(AlarmAccess.describe))])
    }
}

struct CancelAlarmTool: AgentTool {
    let spec = ToolSpec(
        name: "cancel_alarm",
        description: "Cancels an alarm or timer Omni created. Get the id from list_alarms.",
        inputSchema: Schema.object(["id": Schema.string("Alarm id", maxLength: 64)], required: ["id"])
    )
    let displayName = String(localized: "Cancel alarm")
    let risk: ToolRisk = .sensitive

    func confirmationPrompt(for arguments: JSONValue) -> String {
        "Cancel this Omni alarm or timer?"
    }

    func execute(arguments: JSONValue, context: ToolInvocationContext) async throws -> ToolOutcome {
        guard let text = arguments.string("id"), let id = UUID(uuidString: text) else { throw ToolFailure("Invalid id.") }
        guard (try AlarmManager.shared.alarms.contains { $0.id == id }) else { return .failure("No Omni alarm has that id.") }
        try AlarmManager.shared.cancel(id: id)
        let stillThere = (try? AlarmManager.shared.alarms.contains { $0.id == id }) ?? true
        return stillThere ? .failure("The alarm is still scheduled.") : .success("Alarm cancelled")
    }
}
