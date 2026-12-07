import Foundation

/// Configuration for a speech-to-speech session over the OpenAI Realtime
/// WebSocket protocol (also offered by compatible gateways).
public struct RealtimeSessionConfiguration: Sendable, Hashable {
    public enum TurnDetection: Sendable, Hashable {
        case serverVAD(threshold: Double, prefixPaddingMs: Int, silenceDurationMs: Int)
        case semanticVAD(eagerness: String)
    }

    public var instructions: String
    public var voice: String
    public var tools: [ToolSpec]
    public var transcriptionModel: String
    public var turnDetection: TurnDetection
    public var sampleRate: Int
    public var protocolVersion: RealtimeProtocolVersion

    public init(
        instructions: String,
        voice: String = "",
        tools: [ToolSpec] = [],
        transcriptionModel: String = "",
        turnDetection: TurnDetection = .serverVAD(threshold: 0.5, prefixPaddingMs: 300, silenceDurationMs: 600),
        sampleRate: Int = 24_000,
        protocolVersion: RealtimeProtocolVersion = .ga
    ) {
        self.instructions = instructions
        self.voice = voice
        self.tools = tools
        self.transcriptionModel = transcriptionModel
        self.turnDetection = turnDetection
        self.sampleRate = sampleRate
        self.protocolVersion = protocolVersion
    }
}

/// Client → server events.
public enum RealtimeClientEvent {
    public static func sessionUpdate(_ config: RealtimeSessionConfiguration) -> JSONValue {
        let detection: JSONValue = switch config.turnDetection {
        case .serverVAD(let threshold, let prefix, let silence):
            [
                "type": "server_vad",
                "threshold": .number(threshold),
                "prefix_padding_ms": .number(Double(prefix)),
                "silence_duration_ms": .number(Double(silence)),
                "create_response": true,
                "interrupt_response": true,
            ]
        case .semanticVAD(let eagerness):
            ["type": "semantic_vad", "eagerness": .string(eagerness), "create_response": true, "interrupt_response": true]
        }
        switch config.protocolVersion {
        case .ga:
            let tools: [JSONValue] = config.tools.map {
                ["type": "function", "name": .string($0.name), "description": .string($0.description), "parameters": $0.inputSchema]
            }
            var input: [String: JSONValue] = [
                "format": ["type": "audio/pcm", "rate": .number(Double(config.sampleRate))],
                "turn_detection": detection,
                "noise_reduction": ["type": "near_field"],
            ]
            if !config.transcriptionModel.isEmpty {
                input["transcription"] = ["model": .string(config.transcriptionModel)]
            }
            var output: [String: JSONValue] = ["format": ["type": "audio/pcm", "rate": .number(Double(config.sampleRate))]]
            if !config.voice.isEmpty { output["voice"] = .string(config.voice) }
            var session: [String: JSONValue] = [
                "type": "realtime",
                "instructions": .string(config.instructions),
                "output_modalities": ["audio"],
                "audio": ["input": .object(input), "output": .object(output)],
            ]
            if !tools.isEmpty {
                session["tools"] = .array(tools)
                session["tool_choice"] = "auto"
            }
            return ["type": "session.update", "session": .object(session)]
        case .beta:
            var session: [String: JSONValue] = [
                "modalities": ["audio", "text"],
                "instructions": .string(config.instructions),
                "input_audio_format": "pcm16",
                "output_audio_format": "pcm16",
                "turn_detection": detection,
            ]
            if !config.voice.isEmpty { session["voice"] = .string(config.voice) }
            if !config.transcriptionModel.isEmpty {
                session["input_audio_transcription"] = ["model": .string(config.transcriptionModel)]
            }
            if !config.tools.isEmpty {
                session["tools"] = .array(config.tools.map {
                    ["type": "function", "name": .string($0.name), "description": .string($0.description), "parameters": $0.inputSchema]
                })
                session["tool_choice"] = "auto"
            }
            return ["type": "session.update", "session": .object(session)]
        }
    }

    public static func appendAudio(_ pcm16: Data) -> JSONValue {
        ["type": "input_audio_buffer.append", "audio": .string(pcm16.base64EncodedString())]
    }

    public static func clearInputAudio() -> JSONValue { ["type": "input_audio_buffer.clear"] }
    public static func commitInputAudio() -> JSONValue { ["type": "input_audio_buffer.commit"] }
    public static func createResponse() -> JSONValue { ["type": "response.create"] }
    public static func cancelResponse() -> JSONValue { ["type": "response.cancel"] }

    /// Tells the server how much of an assistant audio item was actually played
    /// before the user interrupted, so the conversation history matches what
    /// the user heard.
    public static func truncate(itemID: String, audioEndMs: Int) -> JSONValue {
        ["type": "conversation.item.truncate", "item_id": .string(itemID), "content_index": 0, "audio_end_ms": .number(Double(max(0, audioEndMs)))]
    }

    public static func functionCallOutput(callID: String, output: String) -> JSONValue {
        ["type": "conversation.item.create", "item": ["type": "function_call_output", "call_id": .string(callID), "output": .string(output)]]
    }

    public static func userText(_ text: String) -> JSONValue {
        ["type": "conversation.item.create", "item": ["type": "message", "role": "user", "content": [["type": "input_text", "text": .string(text)]]]]
    }
}

/// Server → client events Omni reacts to. Both GA and beta event names are
/// recognized.
public enum RealtimeServerEvent: Equatable, Sendable {
    case sessionReady
    case speechStarted(itemID: String?)
    case speechStopped
    case audioDelta(itemID: String, pcm16: Data)
    case audioDone(itemID: String?)
    case assistantTranscriptDelta(String)
    case assistantTranscriptDone(String)
    case userTranscript(String)
    case functionCall(callID: String, name: String, arguments: String)
    case responseStarted(id: String?)
    case responseDone(status: String?, usage: TokenUsage?)
    case error(String)
    case ignored(String)

    public static func parse(_ text: String) -> RealtimeServerEvent {
        guard let json = try? JSONValue.parse(text), let type = json["type"]?.stringValue else {
            return .ignored("unparseable")
        }
        switch type {
        case "session.created", "session.updated":
            return .sessionReady
        case "input_audio_buffer.speech_started":
            return .speechStarted(itemID: json["item_id"]?.stringValue)
        case "input_audio_buffer.speech_stopped":
            return .speechStopped
        case "response.output_audio.delta", "response.audio.delta":
            guard let delta = json["delta"]?.stringValue, let data = Data(base64Encoded: delta) else { return .ignored(type) }
            return .audioDelta(itemID: json["item_id"]?.stringValue ?? "", pcm16: data)
        case "response.output_audio.done", "response.audio.done":
            return .audioDone(itemID: json["item_id"]?.stringValue)
        case "response.output_audio_transcript.delta", "response.audio_transcript.delta", "response.output_text.delta", "response.text.delta":
            return .assistantTranscriptDelta(json["delta"]?.stringValue ?? "")
        case "response.output_audio_transcript.done", "response.audio_transcript.done":
            return .assistantTranscriptDone(json["transcript"]?.stringValue ?? "")
        case "conversation.item.input_audio_transcription.completed":
            return .userTranscript(json["transcript"]?.stringValue ?? "")
        case "response.output_item.done":
            // Function calls are taken from the completed output item, which
            // carries call_id, name and arguments in both protocol versions.
            let item = json["item"]
            guard item?["type"]?.stringValue == "function_call",
                  let callID = item?["call_id"]?.stringValue,
                  let name = item?["name"]?.stringValue else { return .ignored(type) }
            return .functionCall(callID: callID, name: name, arguments: item?["arguments"]?.stringValue ?? "{}")
        case "response.created":
            return .responseStarted(id: json["response"]?["id"]?.stringValue)
        case "response.done":
            let response = json["response"]
            let usage = response?["usage"].map {
                TokenUsage(inputTokens: $0["input_tokens"]?.intValue ?? 0, outputTokens: $0["output_tokens"]?.intValue ?? 0)
            }
            return .responseDone(status: response?["status"]?.stringValue, usage: usage)
        case "error":
            return .error(json["error"]?["message"]?.stringValue ?? "Realtime error")
        default:
            return .ignored(type)
        }
    }
}

extension ProviderProfile {
    /// WebSocket URL for realtime sessions, derived from the base URL
    /// (https → wss), e.g. wss://api.openai.com/v1/realtime?model=…
    public func realtimeURL() throws -> URL {
        let base = try normalizedBaseURL()
        guard !modelID.isEmpty else { throw ProviderError.missingModel }
        guard var components = URLComponents(url: base.appendingPathComponent("realtime"), resolvingAgainstBaseURL: false) else {
            throw ProviderError.invalidBaseURL(baseURL)
        }
        components.scheme = components.scheme == "http" ? "ws" : "wss"
        components.queryItems = [URLQueryItem(name: "model", value: modelID)]
        guard let url = components.url else { throw ProviderError.invalidBaseURL(baseURL) }
        return url
    }
}
