import AVFoundation
import Foundation
import OSLog

/// Configures `AVAudioSession` for a two-way voice conversation and reports
/// interruptions (calls, Siri, alarms), route changes (AirPods connecting)
/// and media-server resets.
@MainActor
final class AudioSessionController {
    enum Event {
        case interruptionBegan
        case interruptionEnded(shouldResume: Bool)
        case routeChanged(AVAudioSession.RouteChangeReason)
        case mediaServicesReset
    }

    private let session = AVAudioSession.sharedInstance()
    private let logger = Logger(subsystem: "Omni", category: "AudioSession")
    private var observers: [NSObjectProtocol] = []
    var onEvent: ((Event) -> Void)?

    init() {
        let center = NotificationCenter.default
        observers.append(center.addObserver(forName: AVAudioSession.interruptionNotification, object: nil, queue: .main) { [weak self] note in
            let typeValue = note.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt
            let optionsValue = note.userInfo?[AVAudioSessionInterruptionOptionKey] as? UInt ?? 0
            MainActor.assumeIsolated {
                guard let typeValue, let type = AVAudioSession.InterruptionType(rawValue: typeValue) else { return }
                switch type {
                case .began: self?.onEvent?(.interruptionBegan)
                case .ended: self?.onEvent?(.interruptionEnded(shouldResume: AVAudioSession.InterruptionOptions(rawValue: optionsValue).contains(.shouldResume)))
                @unknown default: break
                }
            }
        })
        observers.append(center.addObserver(forName: AVAudioSession.routeChangeNotification, object: nil, queue: .main) { [weak self] note in
            let reasonValue = note.userInfo?[AVAudioSessionRouteChangeReasonKey] as? UInt ?? 0
            MainActor.assumeIsolated {
                let reason = AVAudioSession.RouteChangeReason(rawValue: reasonValue) ?? .unknown
                self?.onEvent?(.routeChanged(reason))
            }
        })
        observers.append(center.addObserver(forName: AVAudioSession.mediaServicesWereResetNotification, object: nil, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated { self?.onEvent?(.mediaServicesReset) }
        })
    }

    deinit {
        observers.forEach(NotificationCenter.default.removeObserver)
    }

    /// Microphone + speaker with Bluetooth headsets (AirPods) supported.
    func activateForConversation() throws {
        try session.setCategory(
            .playAndRecord,
            mode: .default,
            options: [.defaultToSpeaker, .allowBluetoothHFP, .allowBluetoothA2DP, .duckOthers]
        )
        try? session.setPreferredIOBufferDuration(0.01)
        try session.setActive(true)
    }

    /// Playback only (speaking results when the microphone is not needed).
    func activateForPlayback() throws {
        try session.setCategory(.playback, mode: .spokenAudio, options: [.duckOthers])
        try session.setActive(true)
    }

    func deactivate() {
        do {
            try session.setActive(false, options: .notifyOthersOnDeactivation)
        } catch {
            logger.debug("Deactivate: \(error.localizedDescription, privacy: .public)")
        }
    }

    var currentRouteDescription: String {
        session.currentRoute.outputs.map(\.portName).joined(separator: ", ")
    }

    var isUsingHeadset: Bool {
        session.currentRoute.outputs.contains { [.bluetoothHFP, .bluetoothA2DP, .bluetoothLE, .headphones].contains($0.portType) }
    }

    // MARK: Permissions

    static var microphonePermission: AVAudioApplication.recordPermission {
        AVAudioApplication.shared.recordPermission
    }

    static func requestMicrophone() async -> Bool {
        await AVAudioApplication.requestRecordPermission()
    }
}
