import Foundation

/// Converts between Float32 samples and 16-bit little-endian PCM, the format
/// used by realtime speech APIs.
public enum PCM16 {
    public static func encode(_ samples: [Float]) -> Data {
        var data = Data(capacity: samples.count * 2)
        for sample in samples {
            let clamped = max(-1, min(1, sample))
            let value = Int16(clamped < 0 ? clamped * 32768 : clamped * 32767)
            withUnsafeBytes(of: value.littleEndian) { data.append(contentsOf: $0) }
        }
        return data
    }

    public static func decode(_ data: Data) -> [Float] {
        var samples: [Float] = []
        samples.reserveCapacity(data.count / 2)
        data.withUnsafeBytes { raw in
            let bytes = raw.bindMemory(to: UInt8.self)
            var i = 0
            while i + 1 < bytes.count {
                let value = Int16(bitPattern: UInt16(bytes[i]) | (UInt16(bytes[i + 1]) << 8))
                samples.append(value < 0 ? Float(value) / 32768 : Float(value) / 32767)
                i += 2
            }
        }
        return samples
    }

    /// Duration in milliseconds of mono PCM16 data at `sampleRate`.
    public static func durationMilliseconds(byteCount: Int, sampleRate: Double) -> Int {
        Int((Double(byteCount / 2) / sampleRate * 1000).rounded())
    }
}

/// Simple level metering for UI and voice activity detection.
public enum AudioLevel {
    public static func rms(_ samples: UnsafeBufferPointer<Float>) -> Float {
        guard !samples.isEmpty else { return 0 }
        var sum: Float = 0
        for s in samples { sum += s * s }
        return (sum / Float(samples.count)).squareRoot()
    }

    public static func rms(_ samples: [Float]) -> Float {
        samples.withUnsafeBufferPointer { rms($0) }
    }

    public static func decibels(_ rms: Float) -> Float {
        rms <= 0.000_001 ? -120 : 20 * log10(rms)
    }

    /// Maps dBFS (−60…0) to 0…1 for drawing.
    public static func normalized(decibels db: Float, floor: Float = -60) -> Float {
        guard db > floor else { return 0 }
        return min(1, (db - floor) / -floor)
    }
}

/// Energy-based voice activity detector with an adaptive noise floor.
/// Used for end-of-utterance detection and barge-in in Universal Voice mode.
/// (Realtime providers run their own server-side VAD.)
public struct VoiceActivityDetector: Sendable {
    public enum Event: Equatable, Sendable {
        case speechStarted
        case speechEnded
    }

    public struct Configuration: Sendable, Hashable {
        /// Speech must be this many dB above the noise floor.
        public var thresholdAboveNoiseDB: Float = 12
        /// …and at least this loud in absolute terms.
        public var minimumSpeechDB: Float = -48
        /// Speech must last this long before `speechStarted` fires.
        public var startDurationMs: Double = 120
        /// Silence must last this long before `speechEnded` fires.
        public var endSilenceMs: Double = 900

        public init() {}
    }

    public var configuration: Configuration
    public private(set) var isSpeaking = false
    public private(set) var noiseFloorDB: Float = -60
    private var aboveMs: Double = 0
    private var belowMs: Double = 0

    public init(configuration: Configuration = Configuration()) {
        self.configuration = configuration
    }

    /// Processes one audio frame's level. Returns an event on transitions.
    public mutating func process(decibels db: Float, frameDurationMs: Double) -> Event? {
        let threshold = max(noiseFloorDB + configuration.thresholdAboveNoiseDB, configuration.minimumSpeechDB)
        let loud = db >= threshold
        if !isSpeaking {
            // Track the noise floor while not speaking (fast down, slow up).
            let rate: Float = db < noiseFloorDB ? 0.3 : 0.02
            if !loud { noiseFloorDB += (db - noiseFloorDB) * rate }
            noiseFloorDB = max(-90, min(noiseFloorDB, -20))
        }
        if loud {
            aboveMs += frameDurationMs
            belowMs = 0
            if !isSpeaking, aboveMs >= configuration.startDurationMs {
                isSpeaking = true
                return .speechStarted
            }
        } else {
            belowMs += frameDurationMs
            if !isSpeaking { aboveMs = 0 }
            if isSpeaking, belowMs >= configuration.endSilenceMs {
                isSpeaking = false
                aboveMs = 0
                return .speechEnded
            }
        }
        return nil
    }

    public mutating func reset() {
        isSpeaking = false
        aboveMs = 0
        belowMs = 0
    }
}

/// Keeps a rolling set of coarse levels for the Live Activity waveform glyph.
public struct LevelHistory: Sendable {
    public private(set) var levels: [Double]

    public init(count: Int = 12, initial: Double = 0.15) {
        levels = Array(repeating: initial, count: count)
    }

    public mutating func push(_ level: Double) {
        levels.removeFirst()
        levels.append(min(1, max(0.06, level)))
    }

    /// Quantized copy (fewer distinct states = fewer pointless updates).
    public var quantized: [Double] {
        levels.map { ($0 * 8).rounded() / 8 }
    }
}

/// Recognizes spoken yes/no answers to confirmation prompts (English and
/// Traditional Chinese). Anything ambiguous is `.unclear` and is treated as no.
public enum SpokenConfirmation: Equatable, Sendable {
    case yes
    case no
    case unclear

    private static let negativeEN = ["no", "nope", "don't", "do not", "cancel", "stop", "never mind", "nevermind", "wait", "not now", "negative"]
    private static let positiveEN = ["yes", "yeah", "yep", "yup", "sure", "ok", "okay", "go ahead", "do it", "confirm", "please do", "affirmative", "correct", "send it", "call"]
    private static let negativeZH = ["不要", "不用", "不是", "取消", "停", "算了", "等一下", "先不要", "別", "不"]
    private static let positiveZH = ["是", "好", "對", "要", "確定", "可以", "沒問題", "行", "嗯", "發送", "打"]

    public static func classify(_ transcript: String) -> SpokenConfirmation {
        let text = transcript.lowercased().trimmingCharacters(in: .whitespacesAndNewlines.union(.punctuationCharacters))
        guard !text.isEmpty else { return .unclear }
        let words = Set(text.split(whereSeparator: { !$0.isLetter && $0 != "'" }).map(String.init))
        func containsPhrase(_ phrase: String) -> Bool {
            phrase.contains(" ") || phrase.contains("'") ? text.contains(phrase) : words.contains(phrase)
        }
        // Negatives win: "yes, wait, no" → no.
        if negativeEN.contains(where: containsPhrase) || negativeZH.contains(where: { text.contains($0) }) {
            return .no
        }
        if positiveEN.contains(where: containsPhrase) || positiveZH.contains(where: { text.contains($0) }) {
            return .yes
        }
        return .unclear
    }
}
