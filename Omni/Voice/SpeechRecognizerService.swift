import AVFoundation
import Foundation
import OSLog
import Speech

/// Streaming speech-to-text with Apple's Speech framework. One recognition
/// request per user turn; prefers on-device recognition when available.
final class SpeechRecognizerService: @unchecked Sendable {
    struct Update: Sendable {
        var text: String
        var isFinal: Bool
    }

    private let logger = Logger(subsystem: "Omni", category: "Speech")
    private let lock = NSLock()
    private var recognizer: SFSpeechRecognizer?
    private var request: SFSpeechAudioBufferRecognitionRequest?
    private var task: SFSpeechRecognitionTask?
    private var turnID = 0

    var onUpdate: ((Update) -> Void)?
    var onError: ((Error) -> Void)?

    static var authorization: SFSpeechRecognizerAuthorizationStatus {
        SFSpeechRecognizer.authorizationStatus()
    }

    static func requestAuthorization() async -> Bool {
        await withCheckedContinuation { continuation in
            SFSpeechRecognizer.requestAuthorization { continuation.resume(returning: $0 == .authorized) }
        }
    }

    /// Whether recognition for `localeIdentifier` is possible right now.
    static func isAvailable(localeIdentifier: String) -> Bool {
        SFSpeechRecognizer(locale: Locale(identifier: localeIdentifier))?.isAvailable ?? false
    }

    static func supportsOnDevice(localeIdentifier: String) -> Bool {
        SFSpeechRecognizer(locale: Locale(identifier: localeIdentifier))?.supportsOnDeviceRecognition ?? false
    }

    /// Starts a new turn. Audio is supplied with `append(_:)`.
    func startTurn(localeIdentifier: String, preferOnDevice: Bool, contextualStrings: [String] = []) throws {
        cancel()
        guard let recognizer = SFSpeechRecognizer(locale: Locale(identifier: localeIdentifier)) else {
            throw ToolFailure("Speech recognition does not support \(localeIdentifier).")
        }
        guard recognizer.isAvailable else {
            throw ToolFailure("Speech recognition is not available right now (it may need a network connection).")
        }
        let request = SFSpeechAudioBufferRecognitionRequest()
        request.shouldReportPartialResults = true
        request.addsPunctuation = true
        request.taskHint = .dictation
        request.contextualStrings = Array(contextualStrings.prefix(100))
        if preferOnDevice && recognizer.supportsOnDeviceRecognition {
            request.requiresOnDeviceRecognition = true
        }
        let id: Int = lock.withLock {
            turnID += 1
            self.recognizer = recognizer
            self.request = request
            return turnID
        }
        let task = recognizer.recognitionTask(with: request) { [weak self] result, error in
            guard let self else { return }
            guard self.lock.withLock({ self.turnID == id }) else { return }
            if let result {
                self.onUpdate?(Update(text: result.bestTranscription.formattedString, isFinal: result.isFinal))
            }
            if let error, result == nil || result?.isFinal == false {
                let nsError = error as NSError
                // 216 / 301: request cancelled or ended without speech — not a failure.
                if !(nsError.domain == "kAFAssistantErrorDomain" && [216, 301, 1110].contains(nsError.code)) {
                    self.logger.debug("Recognition error: \(nsError.domain, privacy: .public) \(nsError.code)")
                    self.onError?(error)
                } else {
                    self.onUpdate?(Update(text: "", isFinal: true))
                }
            }
        }
        lock.withLock { self.task = task }
    }

    func append(_ buffer: AVAudioPCMBuffer) {
        let request = lock.withLock { self.request }
        request?.append(buffer)
    }

    /// Signals the end of speech; the final result follows shortly.
    func finishTurn() {
        let request = lock.withLock { self.request }
        request?.endAudio()
    }

    func cancel() {
        let (task, request): (SFSpeechRecognitionTask?, SFSpeechAudioBufferRecognitionRequest?) = lock.withLock {
            turnID += 1
            defer {
                self.task = nil
                self.request = nil
            }
            return (self.task, self.request)
        }
        request?.endAudio()
        task?.cancel()
    }

    var isActive: Bool {
        lock.withLock { request != nil }
    }
}
