import Foundation

/// A structured multi-step plan the model maintains through the built-in
/// `update_plan` tool. Shown in the voice UI, the Live Activity (“Step 2 of 3”)
/// and the task log.
public struct TaskPlan: Codable, Sendable, Hashable {
    public enum StepStatus: String, Codable, Sendable, Hashable, CaseIterable {
        case pending
        case inProgress = "in_progress"
        case completed
        case failed
        case skipped
    }

    public struct Step: Codable, Sendable, Hashable, Identifiable {
        public var id: Int
        public var title: String
        public var status: StepStatus

        public init(id: Int, title: String, status: StepStatus) {
            self.id = id
            self.title = title
            self.status = status
        }
    }

    public var steps: [Step]

    public init(steps: [Step] = []) {
        self.steps = steps
    }

    public var completedCount: Int { steps.filter { $0.status == .completed || $0.status == .skipped }.count }
    public var currentIndex: Int {
        if let index = steps.firstIndex(where: { $0.status == .inProgress }) { return index + 1 }
        return min(completedCount + 1, steps.count)
    }

    public static let toolName = "update_plan"

    public static let toolSpec = ToolSpec(
        name: toolName,
        description: """
        Record or update your plan for a request that needs two or more actions. \
        Call it before the first action with every step pending, then again as steps progress. \
        Do not call it for simple single-step requests.
        """,
        inputSchema: [
            "type": "object",
            "properties": [
                "steps": [
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 10,
                    "items": [
                        "type": "object",
                        "properties": [
                            "title": ["type": "string", "minLength": 1, "maxLength": 120],
                            "status": ["type": "string", "enum": ["pending", "in_progress", "completed", "failed", "skipped"]],
                        ],
                        "required": ["title", "status"],
                        "additionalProperties": false,
                    ],
                ],
            ],
            "required": ["steps"],
            "additionalProperties": false,
        ]
    )

    public init?(arguments: JSONValue) {
        guard let items = arguments["steps"]?.arrayValue else { return nil }
        var steps: [Step] = []
        for (index, item) in items.enumerated() {
            guard let title = item["title"]?.stringValue,
                  let raw = item["status"]?.stringValue,
                  let status = StepStatus(rawValue: raw) else { return nil }
            steps.append(Step(id: index, title: title, status: status))
        }
        self.steps = steps
    }
}
