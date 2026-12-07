import Foundation
import Observation
import OSLog

/// Measures activation latency on the device it runs on.
///
/// Every value shown in Settings › Performance comes from these timestamps on
/// the user's own iPhone; Omni ships no assumed or simulated numbers. Each
/// milestone is also emitted as an `os_signpost` for Instruments.
@MainActor
@Observable
final class PerformanceMonitor {
    static let shared = PerformanceMonitor()

    enum Milestone: String, Codable, CaseIterable, Sendable {
        case intentReceived
        case uiPresented
        case audioSessionActive
        case firstMicBuffer
        case speechStarted
        case firstTranscript
        case speechEnded
        case requestSent
        case firstToken
        case firstAudioOut
        case liveActivityStarted

        var title: LocalizedStringResource {
            switch self {
            case .intentReceived: "Intent received"
            case .uiPresented: "Voice screen shown"
            case .audioSessionActive: "Audio session active"
            case .firstMicBuffer: "Microphone ready"
            case .speechStarted: "Speech detected"
            case .firstTranscript: "First transcript"
            case .speechEnded: "End of your speech"
            case .requestSent: "Request sent"
            case .firstToken: "First model token"
            case .firstAudioOut: "First spoken audio"
            case .liveActivityStarted: "Live Activity started"
            }
        }
    }

    struct Measurement: Codable, Identifiable, Sendable {
        var id = UUID()
        var date: Date
        var source: String
        /// True when this activation launched the process.
        var coldStart: Bool
        /// Milliseconds from process start to the activation (cold starts only).
        var processToActivationMs: Double?
        /// Milliseconds from activation to each milestone.
        var milestones: [String: Double]

        func value(_ milestone: Milestone) -> Double? { milestones[milestone.rawValue] }
    }

    private static let storageKey = "omni.performance.v1"
    private let signposter = OSSignposter(subsystem: "Omni", category: "Activation")
    private let processStart: Date?
    private var hasActivatedInThisProcess = false
    private var activationStart: ContinuousClock.Instant?
    private var current: Measurement?
    private var signpostState: OSSignpostIntervalState?

    private(set) var history: [Measurement] = []

    init() {
        processStart = Self.processStartDate()
        if let data = UserDefaults.standard.data(forKey: Self.storageKey),
           let decoded = try? JSONDecoder().decode([Measurement].self, from: data) {
            history = decoded
        }
    }

    /// Call as early as possible when an activation begins.
    func beginActivation(source: String) {
        finishCurrent()
        let now = Date.now
        let cold = !hasActivatedInThisProcess
        hasActivatedInThisProcess = true
        var processDelta: Double?
        if cold, let processStart {
            let delta = now.timeIntervalSince(processStart) * 1000
            // Only a real cold launch if the process started for this activation.
            if delta < 10_000 { processDelta = delta }
        }
        activationStart = .now
        current = Measurement(date: now, source: source, coldStart: processDelta != nil, processToActivationMs: processDelta, milestones: [:])
        signpostState = signposter.beginInterval("Activation", id: signposter.makeSignpostID())
    }

    func mark(_ milestone: Milestone) {
        guard let start = activationStart, current != nil, current?.milestones[milestone.rawValue] == nil else { return }
        let elapsed = ContinuousClock.now - start
        let ms = Double(elapsed.components.seconds) * 1000 + Double(elapsed.components.attoseconds) / 1e15
        current?.milestones[milestone.rawValue] = ms
        signposter.emitEvent("Milestone", "\(milestone.rawValue, privacy: .public)")
        if milestone == .firstAudioOut || (milestone == .firstToken && current?.source == "shortcut") {
            finishCurrent()
        }
    }

    /// Stores the measurement (if it has milestones) and ends the interval.
    func finishCurrent() {
        if let state = signpostState {
            signposter.endInterval("Activation", state)
            signpostState = nil
        }
        guard let measurement = current, !measurement.milestones.isEmpty else {
            current = nil
            return
        }
        current = nil
        activationStart = nil
        history.insert(measurement, at: 0)
        if history.count > 40 { history.removeLast(history.count - 40) }
        if let data = try? JSONEncoder().encode(history) {
            UserDefaults.standard.set(data, forKey: Self.storageKey)
        }
    }

    func clear() {
        history.removeAll()
        UserDefaults.standard.removeObject(forKey: Self.storageKey)
    }

    func median(_ milestone: Milestone, coldStart: Bool) -> Double? {
        let values = history.filter { $0.coldStart == coldStart }.compactMap { $0.value(milestone) }.sorted()
        guard !values.isEmpty else { return nil }
        return values[values.count / 2]
    }

    /// Median time from the end of the user's speech to the first spoken
    /// audio of the reply (the conversational response latency).
    func medianResponseLatency() -> Double? {
        let values = history.compactMap { m -> Double? in
            guard let end = m.value(.speechEnded), let audio = m.value(.firstAudioOut), audio >= end else { return nil }
            return audio - end
        }.sorted()
        guard !values.isEmpty else { return nil }
        return values[values.count / 2]
    }

    func sampleCount(coldStart: Bool) -> Int {
        history.filter { $0.coldStart == coldStart }.count
    }

    /// Process start time from the kernel (public `sysctl` interface).
    private static func processStartDate() -> Date? {
        var info = kinfo_proc()
        var size = MemoryLayout<kinfo_proc>.stride
        var mib: [Int32] = [CTL_KERN, KERN_PROC, KERN_PROC_PID, getpid()]
        guard sysctl(&mib, u_int(mib.count), &info, &size, nil, 0) == 0 else { return nil }
        let start = info.kp_proc.p_starttime
        return Date(timeIntervalSince1970: Double(start.tv_sec) + Double(start.tv_usec) / 1_000_000)
    }
}
