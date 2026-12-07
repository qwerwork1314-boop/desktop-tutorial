import EventKit
import Foundation
import OmniKit

/// Shared EventKit store with lazy, per-entity authorization.
final class EventStoreAccess: @unchecked Sendable {
    static let shared = EventStoreAccess()
    let store = EKEventStore()

    func reminders() async throws -> EKEventStore {
        switch EKEventStore.authorizationStatus(for: .reminder) {
        case .fullAccess:
            return store
        case .notDetermined:
            guard try await store.requestFullAccessToReminders() else { throw ToolFailure("Reminders access was not granted.") }
            return store
        default:
            throw ToolFailure("Omni has no access to Reminders. The user can allow it in Settings › Apps › Omni.")
        }
    }

    func events(write: Bool) async throws -> EKEventStore {
        switch EKEventStore.authorizationStatus(for: .event) {
        case .fullAccess:
            return store
        case .writeOnly where write:
            return store
        case .notDetermined, .writeOnly:
            guard try await store.requestFullAccessToEvents() else { throw ToolFailure("Calendar access was not granted.") }
            return store
        default:
            throw ToolFailure("Omni has no access to Calendars. The user can allow it in Settings › Apps › Omni.")
        }
    }

    func fetchReminders(matching predicate: NSPredicate) async -> [EKReminder] {
        await withCheckedContinuation { continuation in
            store.fetchReminders(matching: predicate) { reminders in
                continuation.resume(returning: reminders ?? [])
            }
        }
    }
}

private func describe(_ reminder: EKReminder) -> JSONValue {
    var output: [String: JSONValue] = [
        "id": .string(reminder.calendarItemIdentifier),
        "title": .string(reminder.title ?? ""),
        "completed": .bool(reminder.isCompleted),
        "list": .string(reminder.calendar?.title ?? ""),
    ]
    if let due = reminder.dueDateComponents, let date = Calendar.current.date(from: due) {
        output["due"] = .string(ToolDates.iso(date))
    }
    if let notes = reminder.notes, !notes.isEmpty { output["notes"] = .string(String(notes.prefix(300))) }
    return .object(output)
}

private func describe(_ event: EKEvent) -> JSONValue {
    var output: [String: JSONValue] = [
        "id": .string(event.calendarItemIdentifier),
        "title": .string(event.title ?? ""),
        "start": .string(ToolDates.iso(event.startDate)),
        "end": .string(ToolDates.iso(event.endDate)),
        "all_day": .bool(event.isAllDay),
        "calendar": .string(event.calendar?.title ?? ""),
    ]
    if let location = event.location, !location.isEmpty { output["location"] = .string(location) }
    return .object(output)
}

struct CreateReminderTool: AgentTool {
    let spec = ToolSpec(
        name: "create_reminder",
        description: "Creates a reminder in Apple Reminders, optionally with a due date/time.",
        inputSchema: Schema.object([
            "title": Schema.string("What to remember", maxLength: 300),
            "due": Schema.string("Optional due date-time. " + Schema.dateTimeHint, maxLength: 40),
            "notes": Schema.string("Optional notes", maxLength: 2000),
            "list": Schema.string("Optional list name; default list if omitted", maxLength: 100),
            "priority": Schema.enumeration(["none", "low", "medium", "high"], "Priority"),
        ], required: ["title"])
    )
    let displayName = String(localized: "Reminder")
    let risk: ToolRisk = .safe

    func execute(arguments: JSONValue, context: ToolInvocationContext) async throws -> ToolOutcome {
        let store = try await EventStoreAccess.shared.reminders()
        let reminder = EKReminder(eventStore: store)
        reminder.title = arguments.string("title") ?? ""
        reminder.notes = arguments.string("notes")
        if let listName = arguments.string("list") {
            guard let list = store.calendars(for: .reminder).first(where: { $0.title.caseInsensitiveCompare(listName) == .orderedSame }) else {
                return .failure("There is no Reminders list named “\(listName)”.")
            }
            reminder.calendar = list
        } else {
            guard let list = store.defaultCalendarForNewReminders() else { return .failure("No default Reminders list is set.") }
            reminder.calendar = list
        }
        if let dueText = arguments.string("due") {
            guard let due = ToolDates.parse(dueText) else { throw ToolFailure("Could not read the due date “\(dueText)”.") }
            let components: Set<Calendar.Component> = ToolDates.isDateOnly(dueText) ? [.year, .month, .day] : [.year, .month, .day, .hour, .minute]
            reminder.dueDateComponents = Calendar.current.dateComponents(components, from: due)
            if !ToolDates.isDateOnly(dueText) { reminder.addAlarm(EKAlarm(absoluteDate: due)) }
        }
        switch arguments.string("priority") {
        case "high": reminder.priority = 1
        case "medium": reminder.priority = 5
        case "low": reminder.priority = 9
        default: break
        }
        try store.save(reminder, commit: true)
        guard let saved = store.calendarItem(withIdentifier: reminder.calendarItemIdentifier) as? EKReminder else {
            return .failure("The reminder could not be found after saving.")
        }
        return .success("Reminder “\(saved.title ?? "")” added", output: describe(saved))
    }
}

struct ListRemindersTool: AgentTool {
    let spec = ToolSpec(
        name: "list_reminders",
        description: "Lists incomplete reminders (optionally only those due before a date).",
        inputSchema: Schema.object([
            "due_before": Schema.string("Optional. " + Schema.dateTimeHint, maxLength: 40),
            "limit": Schema.integer("Maximum number of reminders", minimum: 1, maximum: 50),
        ])
    )
    let displayName = String(localized: "Reminders")
    let risk: ToolRisk = .privacy
    let producesUntrustedContent = true

    func execute(arguments: JSONValue, context: ToolInvocationContext) async throws -> ToolOutcome {
        let store = try await EventStoreAccess.shared.reminders()
        let dueBefore = ToolDates.parse(arguments.string("due_before"))
        let predicate = store.predicateForIncompleteReminders(withDueDateStarting: nil, ending: dueBefore, calendars: nil)
        let reminders = await EventStoreAccess.shared.fetchReminders(matching: predicate)
        let limit = arguments.int("limit") ?? 20
        let sorted = reminders.sorted {
            let a = $0.dueDateComponents.flatMap { Calendar.current.date(from: $0) } ?? .distantFuture
            let b = $1.dueDateComponents.flatMap { Calendar.current.date(from: $0) } ?? .distantFuture
            return a < b
        }
        return .success("Found \(reminders.count) open reminders",
                        output: ["count": .number(Double(reminders.count)), "reminders": .array(sorted.prefix(limit).map(describe))])
    }
}

struct CompleteReminderTool: AgentTool {
    let spec = ToolSpec(
        name: "complete_reminder",
        description: "Marks a reminder as completed. Get the id from list_reminders.",
        inputSchema: Schema.object(["id": Schema.string("Reminder id", maxLength: 200)], required: ["id"])
    )
    let displayName = String(localized: "Complete reminder")
    let risk: ToolRisk = .safe

    func execute(arguments: JSONValue, context: ToolInvocationContext) async throws -> ToolOutcome {
        let store = try await EventStoreAccess.shared.reminders()
        guard let id = arguments.string("id"), let reminder = store.calendarItem(withIdentifier: id) as? EKReminder else {
            return .failure("No reminder has that id.")
        }
        reminder.isCompleted = true
        try store.save(reminder, commit: true)
        let check = store.calendarItem(withIdentifier: id) as? EKReminder
        return check?.isCompleted == true
            ? .success("Completed “\(reminder.title ?? "")”")
            : .failure("The reminder is still open.")
    }
}

struct CreateEventTool: AgentTool {
    let spec = ToolSpec(
        name: "create_calendar_event",
        description: "Adds an event to the user's default calendar.",
        inputSchema: Schema.object([
            "title": Schema.string("Event title", maxLength: 300),
            "start": Schema.string(Schema.dateTimeHint, maxLength: 40),
            "end": Schema.string("Optional end; default one hour after start. " + Schema.dateTimeHint, maxLength: 40),
            "all_day": Schema.boolean("All-day event"),
            "location": Schema.string("Optional location", maxLength: 300),
            "notes": Schema.string("Optional notes", maxLength: 2000),
            "alert_minutes_before": Schema.integer("Optional alert, minutes before start", minimum: 0, maximum: 10080),
        ], required: ["title", "start"])
    )
    let displayName = String(localized: "Calendar event")
    let risk: ToolRisk = .safe

    func execute(arguments: JSONValue, context: ToolInvocationContext) async throws -> ToolOutcome {
        guard let startText = arguments.string("start"), let start = ToolDates.parse(startText) else {
            throw ToolFailure("Could not read the start time.")
        }
        let allDay = arguments.bool("all_day") ?? ToolDates.isDateOnly(startText)
        var end = ToolDates.parse(arguments.string("end")) ?? start.addingTimeInterval(allDay ? 86_400 : 3600)
        if end <= start { end = start.addingTimeInterval(3600) }
        let store = try await EventStoreAccess.shared.events(write: true)
        guard let calendar = store.defaultCalendarForNewEvents else { return .failure("No default calendar is set.") }
        let event = EKEvent(eventStore: store)
        event.calendar = calendar
        event.title = arguments.string("title") ?? ""
        event.startDate = start
        event.endDate = end
        event.isAllDay = allDay
        event.location = arguments.string("location")
        event.notes = arguments.string("notes")
        if let minutes = arguments.int("alert_minutes_before") {
            event.addAlarm(EKAlarm(relativeOffset: -Double(minutes) * 60))
        }
        try store.save(event, span: .thisEvent, commit: true)
        guard let identifier = event.eventIdentifier, !identifier.isEmpty else {
            return .failure("The event could not be verified after saving.")
        }
        return .success("Added “\(event.title ?? "")” on \(ToolDates.spoken(start))",
                        output: ["id": .string(event.calendarItemIdentifier), "start": .string(ToolDates.iso(start)), "end": .string(ToolDates.iso(end)), "calendar": .string(calendar.title)])
    }
}

struct ListEventsTool: AgentTool {
    let spec = ToolSpec(
        name: "list_calendar_events",
        description: "Lists calendar events between two date-times (default: the next 24 hours).",
        inputSchema: Schema.object([
            "start": Schema.string(Schema.dateTimeHint, maxLength: 40),
            "end": Schema.string(Schema.dateTimeHint, maxLength: 40),
            "limit": Schema.integer("Maximum number of events", minimum: 1, maximum: 50),
        ])
    )
    let displayName = String(localized: "Calendar")
    let risk: ToolRisk = .privacy
    let producesUntrustedContent = true

    func execute(arguments: JSONValue, context: ToolInvocationContext) async throws -> ToolOutcome {
        let start = ToolDates.parse(arguments.string("start")) ?? .now
        var end = ToolDates.parse(arguments.string("end")) ?? start.addingTimeInterval(86_400)
        if end <= start { end = start.addingTimeInterval(86_400) }
        if end.timeIntervalSince(start) > 366 * 86_400 { end = start.addingTimeInterval(366 * 86_400) }
        let store = try await EventStoreAccess.shared.events(write: false)
        let predicate = store.predicateForEvents(withStart: start, end: end, calendars: nil)
        let events = store.events(matching: predicate).sorted { $0.startDate < $1.startDate }
        let limit = arguments.int("limit") ?? 20
        return .success("Found \(events.count) events",
                        output: ["count": .number(Double(events.count)), "events": .array(events.prefix(limit).map(describe))])
    }
}

struct DeleteEventTool: AgentTool {
    let spec = ToolSpec(
        name: "delete_calendar_event",
        description: "Deletes one calendar event. Get the id from list_calendar_events.",
        inputSchema: Schema.object(["id": Schema.string("Event id", maxLength: 300)], required: ["id"])
    )
    let displayName = String(localized: "Delete event")
    let risk: ToolRisk = .destructive

    func confirmationPrompt(for arguments: JSONValue) -> String {
        if let id = arguments.string("id"),
           let event = EventStoreAccess.shared.store.calendarItem(withIdentifier: id) as? EKEvent {
            return "Delete “\(event.title ?? "")” on \(ToolDates.spoken(event.startDate))?"
        }
        return "Delete this calendar event?"
    }

    func execute(arguments: JSONValue, context: ToolInvocationContext) async throws -> ToolOutcome {
        let store = try await EventStoreAccess.shared.events(write: false)
        guard let id = arguments.string("id"), let event = store.calendarItem(withIdentifier: id) as? EKEvent else {
            return .failure("No event has that id.")
        }
        let title = event.title ?? ""
        try store.remove(event, span: .thisEvent, commit: true)
        let gone = store.calendarItem(withIdentifier: id) == nil
        return gone ? .success("Deleted “\(title)”") : .failure("The event still exists.")
    }
}
