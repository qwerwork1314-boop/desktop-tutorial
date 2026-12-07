import Foundation
import Testing
@testable import OmniKit

@Suite struct SentenceSegmenterTests {
    @Test func emitsSentencesAsTheyComplete() {
        var segmenter = SentenceSegmenter()
        var chunks: [String] = []
        for delta in ["Sure! I set a ", "timer for 5 min", "utes. It will ring at 3.", "15 PM. Anything else?"] {
            chunks += segmenter.append(delta)
        }
        chunks += segmenter.finish()
        #expect(chunks == ["Sure!", "I set a timer for 5 minutes.", "It will ring at 3.15 PM.", "Anything else?"])
    }

    @Test func waitsOnAmbiguousTrailingPeriod() {
        var segmenter = SentenceSegmenter()
        #expect(segmenter.append("Pi is 3.").isEmpty)
        #expect(segmenter.append("14 roughly. ") == ["Pi is 3.14 roughly."])
    }

    @Test func abbreviationsDoNotSplit() {
        var segmenter = SentenceSegmenter()
        let chunks = segmenter.append("Meet Dr. Chen at 5 p.m. today. Then lunch.") + segmenter.finish()
        #expect(chunks.first == "Meet Dr. Chen at 5 p.m. today.")
    }

    @Test func chineseSentencesSplitImmediately() {
        var segmenter = SentenceSegmenter()
        #expect(segmenter.append("好的，已經幫你設定鬧鐘。明天早上") == ["好的，已經幫你設定鬧鐘。"])
        #expect(segmenter.finish() == ["明天早上"])
    }

    @Test func longClausesAreSplitForLowLatency() {
        var segmenter = SentenceSegmenter(softLimit: 60, firstChunkMinimum: 20)
        let chunks = segmenter.append("Here is what I found on your calendar for tomorrow, including the dentist")
        #expect(chunks == ["Here is what I found on your calendar for tomorrow,"])
    }

    @Test func markdownIsRemovedForSpeech() {
        let text = "## Result\n**Done** — see [the docs](https://example.com) and `code`.\n- item one\n1. first"
        #expect(SpeechTextSanitizer.clean(text) == "Result\nDone — see the docs and code.\nitem one\nfirst")
    }
}

@Suite struct AudioMathTests {
    @Test func pcm16RoundTrip() {
        let samples: [Float] = [0, 0.5, -0.5, 1, -1, 1.5]
        let data = PCM16.encode(samples)
        #expect(data.count == 12)
        let decoded = PCM16.decode(data)
        for (a, b) in zip(samples.map { max(-1, min(1, $0)) }, decoded) {
            #expect(abs(a - b) < 0.001)
        }
        #expect(PCM16.durationMilliseconds(byteCount: 48_000, sampleRate: 24_000) == 1000)
    }

    @Test func levels() {
        #expect(AudioLevel.decibels(0) == -120)
        #expect(abs(AudioLevel.decibels(1)) < 0.001)
        #expect(AudioLevel.normalized(decibels: -30) == 0.5)
        #expect(abs(AudioLevel.rms([0.5, -0.5, 0.5, -0.5]) - 0.5) < 0.0001)
    }

    @Test func vadDetectsSpeechAndEndOfUtterance() {
        var vad = VoiceActivityDetector()
        var events: [VoiceActivityDetector.Event] = []
        func feed(_ db: Float, frames: Int) {
            for _ in 0..<frames {
                if let e = vad.process(decibels: db, frameDurationMs: 20) { events.append(e) }
            }
        }
        feed(-62, frames: 50)   // 1 s room noise
        feed(-25, frames: 4)    // 80 ms click: too short
        feed(-62, frames: 10)
        #expect(events.isEmpty)
        feed(-22, frames: 40)   // speech
        #expect(events == [.speechStarted])
        feed(-60, frames: 30)   // 600 ms pause: not yet the end
        #expect(events == [.speechStarted])
        feed(-60, frames: 20)   // > 900 ms silence
        #expect(events == [.speechStarted, .speechEnded])
    }

    @Test func levelHistoryIsBoundedAndQuantized() {
        var history = LevelHistory(count: 4)
        for level in [0.0, 0.33, 0.9, 2.0] { history.push(level) }
        #expect(history.levels.count == 4)
        #expect(history.levels.first == 0.06)
        #expect(history.levels.last == 1)
        #expect(history.quantized[1] == 0.375)
    }

    @Test func spokenConfirmation() {
        #expect(SpokenConfirmation.classify("Yes please") == .yes)
        #expect(SpokenConfirmation.classify("ok go ahead.") == .yes)
        #expect(SpokenConfirmation.classify("No, don't send it") == .no)
        #expect(SpokenConfirmation.classify("yes wait no") == .no)
        #expect(SpokenConfirmation.classify("好，確定") == .yes)
        #expect(SpokenConfirmation.classify("不要") == .no)
        #expect(SpokenConfirmation.classify("what's the weather") == .unclear)
        #expect(SpokenConfirmation.classify("") == .unclear)
    }
}

@Suite struct RealtimeProtocolTests {
    let tool = ToolSpec(name: "set_timer", description: "Timer", inputSchema: ["type": "object"])

    @Test func gaSessionUpdate() {
        let config = RealtimeSessionConfiguration(instructions: "Be brief", voice: "voice-a", tools: [tool], transcriptionModel: "stt-model")
        let event = RealtimeClientEvent.sessionUpdate(config)
        #expect(event["type"] == "session.update")
        let session = event["session"]
        #expect(session?["type"] == "realtime")
        #expect(session?["audio"]?["input"]?["format"]?["type"] == "audio/pcm")
        #expect(session?["audio"]?["input"]?["format"]?["rate"] == 24000)
        #expect(session?["audio"]?["input"]?["turn_detection"]?["type"] == "server_vad")
        #expect(session?["audio"]?["input"]?["turn_detection"]?["interrupt_response"] == true)
        #expect(session?["audio"]?["input"]?["transcription"]?["model"] == "stt-model")
        #expect(session?["audio"]?["output"]?["voice"] == "voice-a")
        #expect(session?["tools"]?[0]?["name"] == "set_timer")
        #expect(session?["tools"]?[0]?["type"] == "function")
    }

    @Test func betaSessionUpdate() {
        let config = RealtimeSessionConfiguration(instructions: "x", voice: "", tools: [], protocolVersion: .beta)
        let session = RealtimeClientEvent.sessionUpdate(config)["session"]
        #expect(session?["input_audio_format"] == "pcm16")
        #expect(session?["voice"] == nil)
        #expect(session?["tools"] == nil)
    }

    @Test func serverEvents() {
        let audio = Data([1, 0, 2, 0]).base64EncodedString()
        #expect(RealtimeServerEvent.parse(#"{"type":"response.output_audio.delta","item_id":"i1","delta":"\#(audio)"}"#) == .audioDelta(itemID: "i1", pcm16: Data([1, 0, 2, 0])))
        #expect(RealtimeServerEvent.parse(#"{"type":"response.audio.delta","item_id":"i2","delta":"\#(audio)"}"#) == .audioDelta(itemID: "i2", pcm16: Data([1, 0, 2, 0])))
        #expect(RealtimeServerEvent.parse(#"{"type":"input_audio_buffer.speech_started","item_id":"u1","audio_start_ms":10}"#) == .speechStarted(itemID: "u1"))
        #expect(RealtimeServerEvent.parse(#"{"type":"response.output_item.done","item":{"type":"function_call","call_id":"call_9","name":"set_timer","arguments":"{\"seconds\":60}"}}"#)
            == .functionCall(callID: "call_9", name: "set_timer", arguments: #"{"seconds":60}"#))
        #expect(RealtimeServerEvent.parse(#"{"type":"response.output_item.done","item":{"type":"message"}}"#) == .ignored("response.output_item.done"))
        #expect(RealtimeServerEvent.parse(#"{"type":"conversation.item.input_audio_transcription.completed","transcript":"hello"}"#) == .userTranscript("hello"))
        #expect(RealtimeServerEvent.parse(#"{"type":"response.done","response":{"status":"completed","usage":{"input_tokens":10,"output_tokens":20}}}"#)
            == .responseDone(status: "completed", usage: TokenUsage(inputTokens: 10, outputTokens: 20)))
        #expect(RealtimeServerEvent.parse(#"{"type":"error","error":{"message":"bad"}}"#) == .error("bad"))
        #expect(RealtimeServerEvent.parse("nope") == .ignored("unparseable"))
    }

    @Test func clientEvents() throws {
        #expect(RealtimeClientEvent.truncate(itemID: "a", audioEndMs: 1234)["audio_end_ms"] == 1234)
        #expect(RealtimeClientEvent.functionCallOutput(callID: "c", output: "{}")["item"]?["call_id"] == "c")
        #expect(RealtimeClientEvent.appendAudio(Data([0, 1]))["audio"] == "AAE=")
    }

    @Test func realtimeURL() throws {
        let profile = ProviderProfile(name: "OpenAI", kind: .openAI, modelID: "realtime-model")
        #expect(try profile.realtimeURL().absoluteString == "wss://api.openai.com/v1/realtime?model=realtime-model")
        let local = ProviderProfile(name: "Local", kind: .customOpenAICompatible, baseURL: "http://192.168.1.5:8000/v1", modelID: "m")
        #expect(try local.realtimeURL().scheme == "ws")
    }
}
