import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif
@testable import OmniKit

/// Records requests and replays canned responses.
final class MockTransport: HTTPTransport, @unchecked Sendable {
    struct Response {
        var status: Int = 200
        var body: Data = Data()
        var lines: [String] = []
    }

    private let lock = NSLock()
    private var _requests: [URLRequest] = []
    var response: Response

    init(response: Response) {
        self.response = response
    }

    convenience init(json: String, status: Int = 200) {
        self.init(response: Response(status: status, body: Data(json.utf8)))
    }

    convenience init(sse lines: [String]) {
        self.init(response: Response(lines: lines))
    }

    var requests: [URLRequest] {
        lock.lock(); defer { lock.unlock() }
        return _requests
    }

    var lastBody: JSONValue? {
        guard let data = requests.last?.httpBody else { return nil }
        return try? JSONValue.parse(data: data)
    }

    private func record(_ request: URLRequest) {
        lock.withLock { _requests.append(request) }
    }

    func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        record(request)
        let http = HTTPURLResponse(url: request.url!, statusCode: response.status, httpVersion: "HTTP/1.1", headerFields: nil)!
        return (response.body, http)
    }

    func lines(for request: URLRequest) async throws -> AsyncThrowingStream<String, Error> {
        record(request)
        guard (200..<300).contains(response.status) else {
            throw ProviderError.http(status: response.status, message: ProviderError.message(fromErrorBody: response.body))
        }
        let lines = response.lines
        return AsyncThrowingStream { continuation in
            for line in lines { continuation.yield(line) }
            continuation.finish()
        }
    }
}

/// SSE lines for a list of JSON payloads (each followed by a blank line).
func sse(_ payloads: [String], event: String? = nil, done: Bool = false) -> [String] {
    var lines: [String] = []
    for payload in payloads {
        if let event { lines.append("event: \(event)") }
        lines.append("data: \(payload)")
        lines.append("")
    }
    if done {
        lines.append("data: [DONE]")
        lines.append("")
    }
    return lines
}

/// A provider that returns scripted completions, one per request.
final class ScriptedProvider: LLMProvider, @unchecked Sendable {
    let profile: ProviderProfile
    private let lock = NSLock()
    private var scripts: [[LLMStreamEvent]]
    private(set) var receivedRequests: [LLMRequest] = []

    init(_ scripts: [[LLMStreamEvent]], supportsTools: Bool = true) {
        self.scripts = scripts
        var profile = ProviderProfile(name: "Scripted", kind: .customOpenAICompatible, baseURL: "https://example.invalid/v1", modelID: "scripted-model")
        profile.supportsTools = supportsTools
        self.profile = profile
    }

    var requestCount: Int {
        lock.lock(); defer { lock.unlock() }
        return receivedRequests.count
    }

    func stream(_ request: LLMRequest) -> AsyncThrowingStream<LLMStreamEvent, Error> {
        lock.lock()
        receivedRequests.append(request)
        let events = scripts.isEmpty ? [.textDelta("(no script)"), .finished(.endTurn)] : scripts.removeFirst()
        lock.unlock()
        return AsyncThrowingStream { continuation in
            for event in events { continuation.yield(event) }
            continuation.finish()
        }
    }

    func listModels() async throws -> [ModelInfo] { [ModelInfo(id: "scripted-model")] }
}

/// A test tool that records invocations.
final class RecordingTool: AgentTool, @unchecked Sendable {
    let spec: ToolSpec
    let displayName: String
    let risk: ToolRisk
    let executionContext: ToolExecutionContext
    let producesUntrustedContent: Bool
    let outcome: ToolOutcome
    let delaySeconds: Double
    private let lock = NSLock()
    private var _invocations: [JSONValue] = []

    init(
        name: String,
        risk: ToolRisk = .safe,
        context: ToolExecutionContext = .anywhere,
        untrusted: Bool = false,
        outcome: ToolOutcome = .success("done", output: ["ok": true]),
        schema: JSONValue = ["type": "object", "properties": ["value": ["type": "string"]], "additionalProperties": false],
        delaySeconds: Double = 0
    ) {
        spec = ToolSpec(name: name, description: "Test tool \(name)", inputSchema: schema)
        displayName = name.capitalized
        self.risk = risk
        executionContext = context
        producesUntrustedContent = untrusted
        self.outcome = outcome
        self.delaySeconds = delaySeconds
    }

    var invocations: [JSONValue] {
        lock.lock(); defer { lock.unlock() }
        return _invocations
    }

    func execute(arguments: JSONValue, context: ToolInvocationContext) async throws -> ToolOutcome {
        lock.withLock { _invocations.append(arguments) }
        if delaySeconds > 0 { try await Task.sleep(nanoseconds: UInt64(delaySeconds * 1_000_000_000)) }
        return outcome
    }
}

/// Approves or denies every confirmation and records the requests.
final class FixedConfirmation: AgentConfirmationHandler, @unchecked Sendable {
    let approve: Bool
    private let lock = NSLock()
    private var _requests: [ConfirmationRequest] = []

    init(approve: Bool) { self.approve = approve }

    var requests: [ConfirmationRequest] {
        lock.lock(); defer { lock.unlock() }
        return _requests
    }

    func confirm(_ request: ConfirmationRequest) async -> Bool {
        lock.withLock { _requests.append(request) }
        return approve
    }
}

func toolCall(_ name: String, _ args: String = "{}", id: String = UUID().uuidString) -> LLMStreamEvent {
    .toolCall(ToolCall(id: id, name: name, rawArguments: args))
}

func runAgent(_ engine: AgentEngine, foreground: Bool = true, tainted: Bool = false, input: String = "hi") async throws -> (AgentRunResult, [AgentEvent]) {
    var events: [AgentEvent] = []
    var result: AgentRunResult?
    let context = ToolInvocationContext(sessionID: "test", isForeground: foreground, localeIdentifier: "en_US")
    for try await event in engine.run(systemPrompt: "sys", history: [], userMessage: .user(input), context: context, contextIsTainted: tainted) {
        events.append(event)
        if case .finished(let r) = event { result = r }
    }
    return (result!, events)
}

/// A tool that waits on a continuation that ignores task cancellation, like a
/// system callback or a compose sheet waiting for the user.
struct StubbornTool: AgentTool {
    let name: String
    let holdSeconds: Double
    let timeout: Double?

    var spec: ToolSpec { ToolSpec(name: name, description: "Waits on an uncancellable callback.", inputSchema: ["type": "object"]) }
    var displayName: String { name }
    var risk: ToolRisk { .safe }
    var timeoutSeconds: Double? { timeout }

    func execute(arguments: JSONValue, context: ToolInvocationContext) async throws -> ToolOutcome {
        let hold = holdSeconds
        await withCheckedContinuation { (continuation: CheckedContinuation<Void, Never>) in
            DispatchQueue.global().asyncAfter(deadline: .now() + hold) { continuation.resume() }
        }
        return ToolOutcome(status: .success, output: ["ok": true], summary: "Finished", verified: true)
    }
}
