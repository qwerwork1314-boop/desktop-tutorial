import AVFoundation
import Foundation
import OmniKit
import OSLog

/// One `AVAudioEngine` for both capture and playback.
///
/// Voice processing (Apple's echo cancellation) is enabled on the input node,
/// so Omni's own speech is removed from the microphone signal. That is what
/// makes barge-in (interrupting Omni by talking) reliable on the speaker.
///
/// Callbacks arrive on the audio render thread; consumers must hop to their
/// own isolation.
final class AudioEngineIO: @unchecked Sendable {
    /// Format of audio scheduled for playback: 24 kHz mono Float32.
    static let playbackFormat = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: 24_000, channels: 1, interleaved: false)!
    /// Format sent to realtime APIs: 24 kHz mono Int16.
    static let realtimeFormat = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: 24_000, channels: 1, interleaved: true)!

    private let engine = AVAudioEngine()
    private let player = AVAudioPlayerNode()
    private let logger = Logger(subsystem: "Omni", category: "AudioEngine")
    private let lock = NSLock()

    private var realtimeConverter: AVAudioConverter?
    private var playbackConverters: [String: AVAudioConverter] = [:]
    private var scheduledFrames: AVAudioFramePosition = 0
    private var completedFrames: AVAudioFramePosition = 0
    private var pendingBuffers = 0
    private var generation = 0
    private var inputTapInstalled = false
    private var configurationObserver: NSObjectProtocol?

    /// Raw microphone buffers (for speech recognition).
    var onInputBuffer: ((AVAudioPCMBuffer) -> Void)?
    /// Microphone audio as 24 kHz PCM16 (for realtime APIs). Set before `start`.
    var onRealtimePCM: ((Data) -> Void)?
    /// Input level in dBFS and frame duration in ms.
    var onInputLevel: ((Float, Double) -> Void)?
    /// Output level 0…1 of audio being played.
    var onOutputLevel: ((Float) -> Void)?
    /// All scheduled audio finished playing.
    var onPlaybackDrained: (() -> Void)?
    /// The engine stopped because the hardware configuration changed.
    var onConfigurationChange: (() -> Void)?

    private(set) var isRunning = false
    private(set) var voiceProcessingEnabled = false

    init() {
        engine.attach(player)
        configurationObserver = NotificationCenter.default.addObserver(
            forName: .AVAudioEngineConfigurationChange, object: engine, queue: nil
        ) { [weak self] _ in
            self?.onConfigurationChange?()
        }
    }

    deinit {
        if let configurationObserver { NotificationCenter.default.removeObserver(configurationObserver) }
    }

    /// Starts capture (and playback). Call after the audio session is active.
    func start(captureMicrophone: Bool) throws {
        stop()
        if captureMicrophone {
            do {
                try engine.inputNode.setVoiceProcessingEnabled(true)
                voiceProcessingEnabled = true
            } catch {
                voiceProcessingEnabled = false
                logger.error("Voice processing unavailable: \(error.localizedDescription, privacy: .public)")
            }
        }
        engine.connect(player, to: engine.mainMixerNode, format: Self.playbackFormat)

        if captureMicrophone {
            let input = engine.inputNode
            let inputFormat = input.outputFormat(forBus: 0)
            guard inputFormat.sampleRate > 0, inputFormat.channelCount > 0 else {
                throw ToolFailure("No microphone input is available.")
            }
            realtimeConverter = AVAudioConverter(from: inputFormat, to: Self.realtimeFormat)
            input.installTap(onBus: 0, bufferSize: 1024, format: inputFormat) { [weak self] buffer, _ in
                self?.handleInput(buffer)
            }
            inputTapInstalled = true
        }
        engine.mainMixerNode.installTap(onBus: 0, bufferSize: 1024, format: nil) { [weak self] buffer, _ in
            guard let self, let channel = buffer.floatChannelData?[0], buffer.frameLength > 0 else { return }
            let rms = AudioLevel.rms(UnsafeBufferPointer(start: channel, count: Int(buffer.frameLength)))
            self.onOutputLevel?(AudioLevel.normalized(decibels: AudioLevel.decibels(rms)))
        }
        engine.prepare()
        try engine.start()
        player.play()
        isRunning = true
    }

    func stop() {
        guard isRunning || engine.isRunning else { return }
        lock.withLock { generation += 1 }
        player.stop()
        if inputTapInstalled {
            engine.inputNode.removeTap(onBus: 0)
            inputTapInstalled = false
        }
        engine.mainMixerNode.removeTap(onBus: 0)
        engine.stop()
        if voiceProcessingEnabled {
            try? engine.inputNode.setVoiceProcessingEnabled(false)
            voiceProcessingEnabled = false
        }
        lock.withLock {
            scheduledFrames = 0
            completedFrames = 0
            pendingBuffers = 0
        }
        isRunning = false
    }

    /// Mutes the microphone signal (voice processing keeps running).
    func setInputMuted(_ muted: Bool) {
        if voiceProcessingEnabled { engine.inputNode.isVoiceProcessingInputMuted = muted }
    }

    // MARK: Capture

    private func handleInput(_ buffer: AVAudioPCMBuffer) {
        guard buffer.frameLength > 0 else { return }
        if let channel = buffer.floatChannelData?[0] {
            let rms = AudioLevel.rms(UnsafeBufferPointer(start: channel, count: Int(buffer.frameLength)))
            let ms = Double(buffer.frameLength) / buffer.format.sampleRate * 1000
            onInputLevel?(AudioLevel.decibels(rms), ms)
        }
        onInputBuffer?(buffer)
        if let onRealtimePCM, let converter = realtimeConverter {
            let ratio = Self.realtimeFormat.sampleRate / buffer.format.sampleRate
            let capacity = AVAudioFrameCount(Double(buffer.frameLength) * ratio + 32)
            guard let output = AVAudioPCMBuffer(pcmFormat: Self.realtimeFormat, frameCapacity: capacity) else { return }
            var consumed = false
            var error: NSError?
            converter.convert(to: output, error: &error) { _, status in
                if consumed {
                    status.pointee = .noDataNow
                    return nil
                }
                consumed = true
                status.pointee = .haveData
                return buffer
            }
            if error == nil, output.frameLength > 0, let samples = output.int16ChannelData?[0] {
                onRealtimePCM(Data(bytes: samples, count: Int(output.frameLength) * 2))
            }
        }
    }

    // MARK: Playback

    /// Schedules 24 kHz little-endian PCM16 audio (realtime API output).
    func schedulePCM16(_ data: Data) {
        let samples = PCM16.decode(data)
        guard !samples.isEmpty, let buffer = AVAudioPCMBuffer(pcmFormat: Self.playbackFormat, frameCapacity: AVAudioFrameCount(samples.count)) else { return }
        buffer.frameLength = AVAudioFrameCount(samples.count)
        samples.withUnsafeBufferPointer { source in
            buffer.floatChannelData![0].update(from: source.baseAddress!, count: samples.count)
        }
        schedule(buffer)
    }

    /// Schedules a buffer in any PCM format (e.g. speech synthesizer output).
    func schedule(anyFormat buffer: AVAudioPCMBuffer) {
        guard buffer.frameLength > 0 else { return }
        if buffer.format == Self.playbackFormat {
            schedule(buffer)
            return
        }
        let key = buffer.format.description
        let converter: AVAudioConverter? = lock.withLock {
            if let existing = playbackConverters[key] { return existing }
            let created = AVAudioConverter(from: buffer.format, to: Self.playbackFormat)
            playbackConverters[key] = created
            return created
        }
        guard let converter else { return }
        let ratio = Self.playbackFormat.sampleRate / buffer.format.sampleRate
        let capacity = AVAudioFrameCount(Double(buffer.frameLength) * ratio + 64)
        guard let output = AVAudioPCMBuffer(pcmFormat: Self.playbackFormat, frameCapacity: capacity) else { return }
        var consumed = false
        var error: NSError?
        converter.convert(to: output, error: &error) { _, status in
            if consumed {
                status.pointee = .noDataNow
                return nil
            }
            consumed = true
            status.pointee = .haveData
            return buffer
        }
        if error == nil, output.frameLength > 0 { schedule(output) }
    }

    private func schedule(_ buffer: AVAudioPCMBuffer) {
        guard isRunning else { return }
        let frames = AVAudioFramePosition(buffer.frameLength)
        let scheduledGeneration: Int = lock.withLock {
            scheduledFrames += frames
            pendingBuffers += 1
            return generation
        }
        player.scheduleBuffer(buffer, completionCallbackType: .dataPlayedBack) { [weak self] _ in
            guard let self else { return }
            let drained: Bool = self.lock.withLock {
                // Buffers flushed by stopPlayback() belong to an older generation.
                guard scheduledGeneration == self.generation else { return false }
                self.completedFrames += frames
                self.pendingBuffers = max(0, self.pendingBuffers - 1)
                return self.pendingBuffers == 0
            }
            if drained { self.onPlaybackDrained?() }
        }
        if !player.isPlaying { player.play() }
    }

    var hasPendingPlayback: Bool {
        lock.withLock { pendingBuffers > 0 }
    }

    /// Total frames scheduled so far (at 24 kHz).
    var totalScheduledFrames: AVAudioFramePosition {
        lock.withLock { scheduledFrames }
    }

    /// Frames that finished playing since playback (re)started, at 24 kHz.
    /// Counted per buffer, so accurate to one buffer (tens of milliseconds).
    var playedFrames: AVAudioFramePosition {
        lock.withLock { completedFrames }
    }

    /// Stops playback immediately and drops queued audio (barge-in / stop).
    func stopPlayback() {
        lock.withLock { generation += 1 }
        player.stop()
        lock.withLock {
            scheduledFrames = 0
            completedFrames = 0
            pendingBuffers = 0
        }
        if isRunning { player.play() }
    }
}
