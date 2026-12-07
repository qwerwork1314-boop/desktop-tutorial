import Foundation
import Testing
@testable import OmniKit

@Suite struct JSONValueTests {
    @Test func parsesAndDistinguishesBooleansFromNumbers() throws {
        let value = try JSONValue.parse(#"{"a":true,"b":1,"c":1.5,"d":null,"e":["x"],"f":{"g":"h"}}"#)
        #expect(value["a"] == .bool(true))
        #expect(value["b"] == .number(1))
        #expect(value["b"]?.intValue == 1)
        #expect(value["c"]?.intValue == nil)
        #expect(value["d"]?.isNull == true)
        #expect(value["e"]?[0] == "x")
        #expect(value["f"]?["g"] == "h")
    }

    @Test func serializationIsCompactSortedAndIntegerPreserving() {
        let value: JSONValue = ["b": 2, "a": [1.5, true, nil], "url": "https://x.y/z"]
        #expect(value.serialized() == #"{"a":[1.5,true,null],"b":2,"url":"https://x.y/z"}"#)
    }

    @Test func invalidJSONThrows() {
        #expect(throws: JSONError.self) { try JSONValue.parse("{oops") }
    }

    @Test func scalarFragmentsParse() throws {
        #expect(try JSONValue.parse("\"hi\"") == "hi")
        #expect(try JSONValue.parse("42") == 42)
    }
}

@Suite struct JSONSchemaValidatorTests {
    let schema: JSONValue = [
        "type": "object",
        "properties": [
            "title": ["type": "string", "minLength": 1, "maxLength": 10],
            "minutes": ["type": "integer", "minimum": 1, "maximum": 60],
            "priority": ["type": "string", "enum": ["low", "high"]],
            "tags": ["type": "array", "items": ["type": "string", "pattern": "^[a-z]+$"], "maxItems": 2],
            "note": ["type": ["string", "null"]],
        ],
        "required": ["title"],
        "additionalProperties": false,
    ]

    @Test func acceptsValidInput() {
        #expect(JSONSchemaValidator.isValid(["title": "Buy", "minutes": 5, "priority": "low", "tags": ["home"], "note": nil], against: schema))
    }

    @Test func reportsEachViolation() {
        let violations = JSONSchemaValidator.validate(
            ["minutes": 2.5, "priority": "urgent", "tags": ["Home", "a", "b"], "extra": 1],
            against: schema
        )
        let text = violations.map(\.description).joined(separator: "\n")
        #expect(text.contains("$.title: is required"))
        #expect(text.contains("$.minutes: expected integer"))
        #expect(text.contains("$.priority: must be one of"))
        #expect(text.contains("$.tags: must have at most 2 items"))
        #expect(text.contains("$.tags[0]: does not match pattern"))
        #expect(text.contains("$.extra: no value is allowed here"))
    }

    @Test func rangeChecks() {
        #expect(!JSONSchemaValidator.isValid(["title": "x", "minutes": 0], against: schema))
        #expect(!JSONSchemaValidator.isValid(["title": "", "minutes": 1], against: schema))
        #expect(!JSONSchemaValidator.isValid(["title": "01234567890"], against: schema))
    }

    @Test func anyOfAndOneOf() {
        let s: JSONValue = ["anyOf": [["type": "string"], ["type": "integer"]]]
        #expect(JSONSchemaValidator.isValid("x", against: s))
        #expect(JSONSchemaValidator.isValid(3, against: s))
        #expect(!JSONSchemaValidator.isValid(true, against: s))
    }
}

@Suite struct SSEParserTests {
    @Test func dispatchesOnBlankLinesAndJoinsMultilineData() {
        var parser = SSEParser()
        var events: [SSEEvent] = []
        for line in [": keep-alive", "event: delta", "data: {\"a\":", "data: 1}", "", "data: second", "id: 7", "", ""] {
            if let e = parser.consume(line: line) { events.append(e) }
        }
        #expect(events == [SSEEvent(event: "delta", data: "{\"a\":\n1}"), SSEEvent(event: nil, data: "second", id: "7")])
    }

    @Test func trailingEventIsFlushedAtEnd() {
        var parser = SSEParser()
        #expect(parser.consume(line: "data:no-space") == nil)
        #expect(parser.finish() == SSEEvent(data: "no-space"))
    }

    @Test func lineSplitterPreservesEmptyLinesAndHandlesCRLF() {
        var splitter = LineSplitter()
        var lines = splitter.append(contentsOf: Array("data: a\r\n\r\ndata: b\n\ndata: c\rtail".utf8))
        if let tail = splitter.finish() { lines.append(tail) }
        #expect(lines == ["data: a", "", "data: b", "", "data: c", "tail"])
    }

    @Test func splitterHandlesMultibyteCharactersSplitAcrossChunks() {
        var splitter = LineSplitter()
        let bytes = Array("data: 你好\n".utf8)
        var lines: [String] = []
        lines += splitter.append(contentsOf: bytes[0..<8])
        lines += splitter.append(contentsOf: bytes[8...])
        #expect(lines == ["data: 你好"])
    }
}

@Suite struct URLSafetyPolicyTests {
    let policy = URLSafetyPolicy(allowedAppSchemes: ["music", "maps", "spotify"])

    @Test func webURLs() {
        #expect(policy.evaluateWebURL("https://www.apple.com/iphone") == .allow(URL(string: "https://www.apple.com/iphone")!))
        guard case .requireConfirmation = policy.evaluateWebURL("http://example.com") else { Issue.record("http should confirm"); return }
        guard case .requireConfirmation = policy.evaluateWebURL("https://192.168.1.1/admin") else { Issue.record("IP should confirm"); return }
        guard case .requireConfirmation = policy.evaluateWebURL("https://xn--pple-43d.com") else { Issue.record("punycode should confirm"); return }
        for bad in ["javascript:alert(1)", "file:///etc/passwd", "https://user:pw@bank.com", "https://a.com/ x", "data:text/html,hi", ""] {
            guard case .reject = policy.evaluateWebURL(bad) else { Issue.record("should reject \(bad)"); continue }
        }
    }

    @Test func appURLsUseTheAllowlist() {
        #expect(policy.evaluateAppURL("music://") == .allow(URL(string: "music://")!))
        #expect(policy.evaluateAppURL("Spotify://track/1") == .allow(URL(string: "Spotify://track/1")!))
        for bad in ["tel:+15555550100", "sms:123", "shortcuts://run-shortcut?name=x", "prefs:root=WIFI", "App-Prefs:root", "unknownapp://"] {
            guard case .reject = policy.evaluateAppURL(bad) else { Issue.record("should reject \(bad)"); continue }
        }
    }
}

@Suite struct ShortcutBridgeTests {
    @Test func toolNameRules() {
        #expect(ShortcutToolDefinition.isValidToolName("set_low_power"))
        #expect(!ShortcutToolDefinition.isValidToolName("Set-Low"))
        #expect(!ShortcutToolDefinition.isValidToolName("x"))
        #expect(!ShortcutToolDefinition.isValidToolName("1abc"))
        let def = ShortcutToolDefinition(toolName: "create_reminder", toolDescription: "short", shortcutName: "")
        let errors = def.validationErrors(reservedNames: ["create_reminder"])
        #expect(errors.count == 3)
    }

    @Test func destructiveShortcutsAlwaysConfirm() {
        let def = ShortcutToolDefinition(toolName: "erase_notes", toolDescription: "Deletes all notes", shortcutName: "Erase", risk: .destructive, confirmation: .never)
        #expect(def.effectiveConfirmation == .always)
    }

    @Test func runURLEncodesEverythingStrictly() throws {
        let token = XCallbackBridge.makeToken()
        let url = try #require(XCallbackBridge.runShortcutURL(shortcutName: "Set Focus & Mode", inputText: #"{"mode":"Work"}"#, callbackScheme: "omni", token: token))
        let text = url.absoluteString
        #expect(text.hasPrefix("shortcuts://x-callback-url/run-shortcut?name=Set%20Focus%20%26%20Mode&input=text&text=%7B%22mode%22%3A%22Work%22%7D"))
        #expect(text.contains("x-success=omni%3A%2F%2Fx-callback%2Fsuccess%2F\(token)"))
        let items = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems ?? []
        #expect(items.first { $0.name == "x-cancel" }?.value == "omni://x-callback/cancel/\(token)")
        #expect(items.first { $0.name == "text" }?.value == #"{"mode":"Work"}"#)
    }

    @Test func callbackParsing() throws {
        let token = XCallbackBridge.makeToken()
        let success = try #require(XCallbackBridge.parseCallback(URL(string: "omni://x-callback/success/\(token)?result=Low%20Power%20On")!, expectedScheme: "omni"))
        #expect(success == XCallbackBridge.Callback(token: token, outcome: .success("Low Power On")))
        let error = XCallbackBridge.parseCallback(URL(string: "omni://x-callback/error/\(token)?errorMessage=Nope")!, expectedScheme: "omni")
        #expect(error?.outcome == .error("Nope"))
        #expect(XCallbackBridge.parseCallback(URL(string: "omni://x-callback/cancel/\(token)")!, expectedScheme: "omni")?.outcome == .cancelled)
        #expect(XCallbackBridge.parseCallback(URL(string: "omni://x-callback/success/short")!, expectedScheme: "omni") == nil)
        #expect(XCallbackBridge.parseCallback(URL(string: "evil://x-callback/success/\(token)")!, expectedScheme: "omni") == nil)
    }

    @Test func brokerMatchesTokensAndTimesOut() async {
        let broker = CallbackBroker()
        let token = await broker.issueToken()
        async let outcome = broker.wait(for: token, timeout: 5)
        try? await Task.sleep(nanoseconds: 50_000_000)
        let forged = await broker.deliver(.init(token: XCallbackBridge.makeToken(), outcome: .success("forged")))
        #expect(forged == false)
        _ = await broker.deliver(.init(token: token, outcome: .success("real")))
        #expect(await outcome == .success("real"))

        let lonely = await broker.wait(for: XCallbackBridge.makeToken(), timeout: 0.1)
        #expect(lonely == nil)
    }

    @Test func brokerKeepsEarlyCallbacksOnlyForIssuedTokens() async {
        let broker = CallbackBroker()
        // A fast Shortcut can call back before the waiter registers.
        let token = await broker.issueToken()
        #expect(await broker.deliver(.init(token: token, outcome: .success("fast"))))
        #expect(await broker.wait(for: token, timeout: 1) == .success("fast"))
        // The token is single-use.
        #expect(await broker.deliver(.init(token: token, outcome: .success("replay"))) == false)

        // Callbacks for tokens Omni never issued are dropped, not buffered.
        let forgedToken = XCallbackBridge.makeToken()
        #expect(await broker.deliver(.init(token: forgedToken, outcome: .success("forged"))) == false)
        #expect(await broker.wait(for: forgedToken, timeout: 0.1) == nil)

        // After a timeout the token is retired; a late callback is ignored.
        let slow = await broker.issueToken()
        #expect(await broker.wait(for: slow, timeout: 0.05) == nil)
        #expect(await broker.deliver(.init(token: slow, outcome: .success("late"))) == false)
    }

    @Test func resultValidation() {
        #expect(ShortcutResultValidation.nonEmpty.validate("  ").ok == false)
        #expect(ShortcutResultValidation.contains("on").validate("Wi-Fi ON").ok)
        #expect(ShortcutResultValidation.regex("^\\d+%$").validate("80%").ok)
        #expect(!ShortcutResultValidation.regex("^\\d+%$").validate("eighty").ok)
        let schema: JSONValue = ["type": "object", "properties": ["ok": ["type": "boolean"]], "required": ["ok"]]
        #expect(ShortcutResultValidation.jsonSchema(schema).validate(#"{"ok":true}"#).ok)
        #expect(!ShortcutResultValidation.jsonSchema(schema).validate("done").ok)
    }
}

@Suite struct UsageAndPromptTests {
    @Test func costEstimateAndBudget() {
        let limit = SpendingLimit(monthlyBudgetUSD: 5, inputPricePerMillionTokensUSD: 2, outputPricePerMillionTokensUSD: 8, maxRequestsPerDay: 100)
        let cost = SpendingLimiter.estimatedCost(inputTokens: 1_000_000, outputTokens: 250_000, limit: limit)
        #expect(cost == 4)
        #expect(SpendingLimiter.check(limit: limit, monthToDate: UsageTotals(inputTokens: 1_000_000, outputTokens: 250_000), today: UsageTotals(requests: 3)) == .allowed)
        guard case .blocked = SpendingLimiter.check(limit: limit, monthToDate: UsageTotals(inputTokens: 1_000_000, outputTokens: 400_000), today: UsageTotals()) else {
            Issue.record("budget should block"); return
        }
        guard case .blocked = SpendingLimiter.check(limit: limit, monthToDate: UsageTotals(), today: UsageTotals(requests: 100)) else {
            Issue.record("daily limit should block"); return
        }
        #expect(SpendingLimiter.estimatedCost(inputTokens: 10, outputTokens: 10, limit: SpendingLimit()) == nil)
    }

    @Test func windowNeverStartsWithOrphanedToolMessages() {
        let call = ToolCall(id: "c", name: "t", arguments: [:])
        let messages: [LLMMessage] = [
            .user("one"),
            .assistant("", toolCalls: [call]),
            .toolResult(ToolResultContent(toolCallID: "c", toolName: "t", content: "x", isError: false)),
            .assistant("done"),
            .user("two"),
            .assistant("ok"),
        ]
        let trimmed = ConversationWindow.trim(messages, maxMessages: 4, maxCharacters: 10_000)
        #expect(trimmed.first?.role == .user)
        #expect(trimmed.first?.text == "two")
        #expect(ConversationWindow.trim(messages, maxMessages: 100, maxCharacters: 10_000).count == 6)
    }

    @Test func systemPromptCarriesTimeLanguageAndRules() {
        let date = Date(timeIntervalSince1970: 1_800_000_000)
        let prompt = AssistantPromptBuilder.systemPrompt(
            mode: .voice, now: date, timeZone: TimeZone(identifier: "Asia/Taipei")!, localeIdentifier: "zh_TW",
            canUseForegroundActions: false, customInstructions: "Call me Sam."
        )
        #expect(prompt.contains("Asia/Taipei"))
        #expect(prompt.contains("+08:00"))
        #expect(prompt.contains("Traditional Chinese"))
        #expect(prompt.contains("spoken aloud"))
        #expect(prompt.contains("running in the background"))
        #expect(prompt.contains("Call me Sam."))
        #expect(prompt.contains("verified"))
    }
}
