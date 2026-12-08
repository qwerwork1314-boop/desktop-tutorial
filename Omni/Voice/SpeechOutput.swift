import AVFoundation
import Foundation
import OmniKit
import OSLog

/// Speaks reply sentences as they stream in.
///
/// Audio is rendered into the shared `AudioEngineIO` (not played by the
/// system synthesizer directly), so echo cancellation can remove it from the
/// microphone and the user can interrupt.
@MainActor
final class SpeechOutput {
    enum Engine {
        case system
        case provider(ProviderProfile, ProviderCredentials)
    }

    private let logger = Logger(subsystem: "Omni", category: "SpeechOutput")
    private let synthesizer = AVSpeechSynthesizer()
    private let audio: AudioEngineIO
    private var queue: [String] = []
    private var worker: Task<Void, Never>?
    private var generation = 0

    var engine: Engine = .system
    var englishVoiceIdentifier: String?
    var chineseVoiceIdentifier: String?
    var rateMultiplier: Double = 1
    var onFirstAudio: (() -> Void)?
    /// All queued speech has been synthesized and played.
    var onFinished: (() -> Void)?
    var onError: ((Error) -> Void)?

    private(set) var isSpeaking = false

    init(audio: AudioEngineIO) {
        self.audio = audio
        synthesizer.usesApplicationAudioSession = true
    }

    func enqueue(_ text: String) {
        let clean = SpeechTextSanitizer.clean(text)
        guard !clean.isEmpty else { return }
        queue.append(clean)
        isSpeaking = true
        if worker == nil { startWorker() }
    }

    /// Stops immediately and clears the queue.
    func stop() {
        generation += 1
        queue.removeAll()
        worker?.cancel()
        worker = nil
        if synthesizer.isSpeaking { synthesizer.stopSpeaking(at: .immediate) }
        audio.stopPlayback()
        isSpeaking = false
    }

    /// Called when the engine's playback queue drains.
    func playbackDrained() {
        guard worker == nil, queue.isEmpty, isSpeaking, !audio.hasPendingPlayback else { return }
        isSpeaking = false
        onFinished?()
    }

    private func startWorker() {
        let currentGeneration = generation
        worker = Task { [weak self] in
            while let self, !Task.isCancelled, self.generation == currentGeneration, !self.queue.isEmpty {
                let sentence = self.queue.removeFirst()
                do {
                    switch self.engine {
                    case .system:
                        try await self.renderSystem(sentence, generation: currentGeneration)
                    case .provider(let profile, let credentials):
                        do {
                            try await self.renderRemote(sentence, profile: profile, credentials: credentials, generation: currentGeneration)
                        } catch is CancellationError {
                            throw CancellationError()
                        } catch {
                            try Task.checkCancellation()
                            guard self.generation == currentGeneration else { throw CancellationError() }
                            if profile.kind == .miniMax {
                                self.onError?(error)
                                self.queue.removeAll()
                                break
                            }
                            self.logger.error("Remote speech failed, using on-device voice: \(error.localizedDescription, privacy: .public)")
                            try await self.renderSystem(sentence, generation: currentGeneration)
                        }
                    }
                } catch {
                    guard !Task.isCancelled, self.generation == currentGeneration else { break }
                    self.onError?(error)
                }
            }
            guard let self, self.generation == currentGeneration else { return }
            self.worker = nil
            if !self.audio.hasPendingPlayback { self.playbackDrained() }
        }
    }

    // MARK: On-device voices

    static func containsCJK(_ text: String) -> Bool {
        text.unicodeScalars.contains { (0x4E00...0x9FFF).contains($0.value) || (0x3400...0x4DBF).contains($0.value) || (0x3000...0x303F).contains($0.value) }
    }

    /// The best installed voice for a language (premium > enhanced > default).
    static func bestVoice(language: String) -> AVSpeechSynthesisVoice? {
        let voices = AVSpeechSynthesisVoice.speechVoices().filter { $0.language == language }
        return voices.max { $0.quality.rawValue < $1.quality.rawValue } ?? AVSpeechSynthesisVoice(language: language)
    }

    private func voice(for text: String) -> AVSpeechSynthesisVoice? {
        if Self.containsCJK(text) {
            return chineseVoiceIdentifier.flatMap(AVSpeechSynthesisVoice.init(identifier:)) ?? Self.bestVoice(language: "zh-TW")
        }
        return englishVoiceIdentifier.flatMap(AVSpeechSynthesisVoice.init(identifier:)) ?? Self.bestVoice(language: "en-US")
    }

    private func renderSystem(_ text: String, generation currentGeneration: Int) async throws {
        let utterance = AVSpeechUtterance(string: text)
        utterance.voice = voice(for: text)
        let base = Double(AVSpeechUtteranceDefaultSpeechRate)
        utterance.rate = Float(min(Double(AVSpeechUtteranceMaximumSpeechRate), max(Double(AVSpeechUtteranceMinimumSpeechRate), base * rateMultiplier)))
        utterance.prefersAssistiveTechnologySettings = false

        let stream = AsyncStream<AVAudioPCMBuffer> { continuation in
            synthesizer.write(utterance) { buffer in
                guard let pcm = buffer as? AVAudioPCMBuffer else { return }
                if pcm.frameLength == 0 {
                    continuation.finish()
                } else {
                    continuation.yield(pcm)
                }
            }
        }
        for await buffer in stream {
            try Task.checkCancellation()
            guard generation == currentGeneration else { throw CancellationError() }
            audio.schedule(anyFormat: buffer)
            if let onFirstAudio {
                self.onFirstAudio = nil
                onFirstAudio()
            }
        }
    }

    // MARK: Provider voices (OpenAI-compatible /audio/speech)

    private func renderRemote(_ text: String, profile: ProviderProfile, credentials: ProviderCredentials, generation currentGeneration: Int) async throws {
        if profile.kind == .miniMax {
            let mp3 = try await MiniMaxSpeechClient.synthesize(
                text, voiceID: profile.voiceName, credentials: credentials, timeout: profile.timeoutSeconds, baseURL: profile.baseURL
            )
            try Task.checkCancellation()
            guard generation == currentGeneration else { throw CancellationError() }

            let url = FileManager.default.temporaryDirectory.appendingPathComponent("\(UUID()).mp3")
            defer { try? FileManager.default.removeItem(at: url) }
            try mp3.write(to: url)
            let file = try AVAudioFile(forReading: url)
            let capacity = AVAudioFrameCount(max(1, file.processingFormat.sampleRate / 10))
            var scheduled = false
            while true {
                try Task.checkCancellation()
                guard generation == currentGeneration else { throw CancellationError() }
                guard let pcm = AVAudioPCMBuffer(pcmFormat: file.processingFormat, frameCapacity: capacity) else {
                    throw ProviderError.decoding("Could not allocate MiniMax playback buffer.")
                }
                try file.read(into: pcm)
                guard pcm.frameLength > 0 else { break }
                audio.schedule(anyFormat: pcm)
                scheduled = true
                if let onFirstAudio {
                    self.onFirstAudio = nil
                    onFirstAudio()
                }
                await Task.yield()
            }
            guard scheduled else { throw ProviderError.decoding("Empty MiniMax MP3.") }
            return
        }
        guard !profile.voiceName.isEmpty, !profile.modelID.isEmpty else {
            throw ProviderError.unsupported("Set a speech model and voice name for the speech provider.")
        }
        let base = try profile.normalizedBaseURL()
        var request = URLRequest(url: base.appendingPathComponent("audio/speech"))
        request.httpMethod = "POST"
        request.timeoutInterval = profile.timeoutSeconds
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        if let key = credentials.apiKey, !key.isEmpty {
            request.setValue("Bearer \(key)", forHTTPHeaderField: "Authorization")
        }
        for header in profile.headers where header.validationError == nil {
            let value = header.isSecret ? (credentials.secretHeaderValues[header.name] ?? "") : header.value
            if !value.isEmpty { request.setValue(value, forHTTPHeaderField: header.name) }
        }
        let body: JSONValue = [
            "model": .string(profile.modelID),
            "input": .string(text),
            "voice": .string(profile.voiceName),
            "response_format": "pcm",
        ]
        request.httpBody = body.serializedData()

        let (bytes, response) = try await URLSession.shared.bytes(for: request)
        guard let http = response as? HTTPURLResponse else { throw ProviderError.decoding("No HTTP response") }
        guard (200..<300).contains(http.statusCode) else {
            var data = Data()
            for try await byte in bytes.prefix(4000) { data.append(byte) }
            throw ProviderError.http(status: http.statusCode, message: ProviderError.message(fromErrorBody: data))
        }
        // 24 kHz, 16-bit little-endian mono PCM, scheduled in ~100 ms chunks.
        var chunk = Data()
        chunk.reserveCapacity(4800)
        for try await byte in bytes {
            chunk.append(byte)
            if chunk.count >= 4800 {
                guard generation == currentGeneration else { throw CancellationError() }
                audio.schedulePCM16(chunk)
                chunk.removeAll(keepingCapacity: true)
                if let onFirstAudio {
                    self.onFirstAudio = nil
                    onFirstAudio()
                }
            }
        }
        if chunk.count >= 2, generation == currentGeneration {
            if chunk.count % 2 == 1 { chunk.removeLast() }
            audio.schedulePCM16(chunk)
        }
    }
}
