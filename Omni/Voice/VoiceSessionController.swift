import AVFoundation
import Foundation
import Observation
import OmniKit
import OSLog
import UIKit

/// One line in the on-screen conversation.
struct TranscriptEntry: Identifiable, Hashable {
    enum Role: Hashable {
        case user, assistant, tool, notice
    }

    let id = UUID()
    var role: Role
    var text: String
    var toolStatus: ToolExecutionRecord.Status?
    var toolCallID: String?
}

/// Runs a hands-free voice conversation.
///
/// Universal mode: microphone → Apple speech recognition → any configured
/// text model (with tools) → sentence-by-sentence speech synthesis.
/// Realtime mode: microphone ⇄ OpenAI-Realtime-compatible WebSocket.
///
/// The microphone is only active while a session is visible to the user
/// (orange indicator + Dynamic Island), turns off after the idle timeout and
/// at the maximum session length, and every stop path tears audio down.
@MainActor
@Observable
final class VoiceSessionController {
    enum TurnMode {
        case normal
        case confirmation
    }

    // MARK: Observable state

    private(set) var isActive = false
    private(set) var phase: AssistantPhase = .completed
    private(set) var micActive = false
    private(set) var liveTranscript = ""
    private(set) var assistantDraft = ""
    private(set) var entries: [TranscriptEntry] = []
    private(set) var inputLevel: Double = 0
    private(set) var outputLevel: Double = 0
    private(set) var errorMessage: String?
    private(set) var modelName = ""
    private(set) var mode: VoiceMode = .universal
    private(set) var plan: TaskPlan?
    private(set) var currentToolName: String?
    private(set) var routeDescription = ""

    // MARK: Dependencies

    private let logger = Logger(subsystem: "Omni", category: "Voice")
    private let audioSession = AudioSessionController()
    private let audio = AudioEngineIO()
    private let recognizer = SpeechRecognizerService()
    private let realtime = RealtimeConnection()
    @ObservationIgnored private lazy var speech = SpeechOutput(audio: audio)
    private var liveActivity: LiveActivityController { AssistantCoordinator.shared.liveActivity }
    private var settings: OmniSettings { SettingsStore.shared.settings }

    // MARK: Session state

    private var sessionID = UUID().uuidString
    private var conversationID = UUID()
    private var conversationTitle = ""
    private var history: [LLMMessage] = []
    private var contextTainted = false
    private var vad = VoiceActivityDetector()
    private var levelHistory = LevelHistory()
    private var turnMode: TurnMode = .normal
    private var segmenter = SentenceSegmenter()
    private var profile: ProviderProfile?
    private var agentTask: Task<Void, Never>?
    private var agentRunning = false
    private var pendingUserMessage: LLMMessage?
    private var realtimeTask: Task<Void, Never>?
    private var realtimeExecutor: ToolCallExecutor?
    private var realtimeCallTasks: [Task<Void, Never>] = []
    private var realtimeResponseHadCalls = false
    private var realtimeTranscript: [LLMMessage] = []
    private var currentAudioItemID: String?
    private var audioItemStartFrame: AVAudioFramePosition = 0
    private var timerTask: Task<Void, Never>?
    private var finalTranscriptTimeout: Task<Void, Never>?
    private var startedAt = Date()
    private var lastSpeechAt = Date()
    private var bargeInMilliseconds: Double = 0
    private var confirmationAttempts = 0
    private var awaitingFinalTranscript = false
    private var interrupted = false
    private var firstAudioMarked = false

    init() {
        audioSession.onEvent = { [weak self] event in self?.handleAudioSessionEvent(event) }
    }

    // MARK: Start / stop

    /// Starts a session. Returns false if it could not start (the reason is in `errorMessage`).
    @discardableResult
    func start(source: ActivationSource) async -> Bool {
        if isActive { return true }
        resetState()
        isActive = true
        setPhase(.starting)

        // Pick the model for the selected voice mode.
        mode = settings.voice.mode
        let chosen: ProviderProfile
        do {
            if mode == .realtime,
               let realtimeProfile = try? AssistantRuntime.profile(for: .realtime),
               realtimeProfile.kind.supportsRealtimeVoice {
                chosen = realtimeProfile
            } else {
                if mode == .realtime {
                    mode = .universal
                    addNotice(String(localized: "Realtime voice is not set up; using Universal voice mode."))
                }
                do {
                    chosen = try AssistantRuntime.profile(for: .voice)
                } catch {
                    chosen = try AssistantRuntime.profile(for: .text)
                    addNotice(String(localized: "Voice is using your Text chat model."))
                }
            }
        } catch {
            await fail(String(localized: "Set a working Voice conversation or Text chat model in Settings › Default models. \(error.localizedDescription)"))
            return false
        }
        profile = chosen
        modelName = chosen.displayModel

        // Live Activity starts in parallel with permission and audio setup.
        let activityTask = Task { [liveActivity, sessionID, modelName] in
            let started = await liveActivity.start(
                sessionID: sessionID,
                modelName: modelName,
                micActive: false,
                preferences: SettingsStore.shared.liveActivityPreferences
            )
            if started { PerformanceMonitor.shared.mark(.liveActivityStarted) }
        }

        guard await ensureMicrophonePermission() else {
            await activityTask.value
            await fail(String(localized: "Microphone access is off. Allow it in Settings › Apps › Omni › Microphone, or type your request instead."))
            return false
        }
        if mode == .universal {
            guard await ensureSpeechPermission() else {
                await activityTask.value
                await fail(String(localized: "Speech recognition is off. Allow it in Settings › Apps › Omni, or type your request instead."))
                return false
            }
            guard SpeechRecognizerService.isAvailable(localeIdentifier: settings.voice.recognitionLocale) else {
                await activityTask.value
                await fail(String(localized: "Speech recognition for \(settings.voice.recognitionLocale) is not available right now."))
                return false
            }
        }

        do {
            try audioSession.activateForConversation()
            PerformanceMonitor.shared.mark(.audioSessionActive)
            configureAudioCallbacks()
            configureSpeechOutput()
            try audio.start(captureMicrophone: true)
            routeDescription = audioSession.currentRouteDescription
        } catch {
            await activityTask.value
            await fail(String(localized: "The microphone could not start: \(error.localizedDescription)"))
            return false
        }

        ConfirmationCenter.shared.onRequest = { [weak self] request in self?.handleConfirmationRequest(request) }
        startTimers()
        await activityTask.value

        if mode == .realtime {
            startRealtime(profile: chosen)
        } else {
            beginListening(.normal)
        }
        return isActive
    }

    /// Ends the session and releases the microphone.
    func stop(reason: StopReason) async {
        guard isActive else { return }
        isActive = false
        timerTask?.cancel()
        timerTask = nil
        finalTranscriptTimeout?.cancel()
        agentTask?.cancel()
        agentTask = nil
        agentRunning = false
        realtimeTask?.cancel()
        realtimeTask = nil
        realtimeCallTasks.forEach { $0.cancel() }
        realtimeCallTasks.removeAll()
        ConfirmationCenter.shared.onRequest = nil
        ConfirmationCenter.shared.cancelAll()
        recognizer.cancel()
        speech.stop()
        audio.stop()
        realtime.close()
        audioSession.deactivate()
        micActive = false
        saveRealtimeTranscript()

        let terminal: AssistantPhase
        let detail: String
        switch reason {
        case .completed:
            terminal = .completed
            detail = String(localized: "Done")
        case .userStopped:
            terminal = .cancelled
            detail = String(localized: "Stopped")
        case .timeout:
            terminal = .completed
            detail = String(localized: "Microphone off after inactivity")
        case .failed(let message):
            terminal = .failed
            detail = message
        }
        phase = terminal
        await liveActivity.finish(phase: terminal, detail: String(detail.prefix(120)), lingerSeconds: settings.island.lingerSeconds)
        PerformanceMonitor.shared.finishCurrent()
        if settings.voice.feedbackTones { Haptics.stop() }
    }

    private func fail(_ message: String) async {
        errorMessage = message
        addNotice(message)
        Haptics.error()
        await stop(reason: .failed(message))
    }

    private func resetState() {
        sessionID = UUID().uuidString
        conversationID = UUID()
        conversationTitle = ""
        history = []
        contextTainted = false
        entries = []
        liveTranscript = ""
        assistantDraft = ""
        errorMessage = nil
        plan = nil
        currentToolName = nil
        vad = VoiceActivityDetector()
        vad.configuration.endSilenceMs = settings.voice.endOfTurnSilenceMs
        levelHistory = LevelHistory()
        segmenter = SentenceSegmenter()
        pendingUserMessage = nil
        realtimeTranscript = []
        realtimeResponseHadCalls = false
        currentAudioItemID = nil
        startedAt = .now
        lastSpeechAt = .now
        confirmationAttempts = 0
        interrupted = false
        firstAudioMarked = false
    }

    // MARK: Permissions

    private func ensureMicrophonePermission() async -> Bool {
        switch AudioSessionController.microphonePermission {
        case .granted: return true
        case .denied: return false
        default: return await AudioSessionController.requestMicrophone()
        }
    }

    private func ensureSpeechPermission() async -> Bool {
        switch SpeechRecognizerService.authorization {
        case .authorized: return true
        case .notDetermined: return await SpeechRecognizerService.requestAuthorization()
        default: return false
        }
    }

    // MARK: Audio plumbing

    private func configureAudioCallbacks() {
        let recognizer = recognizer
        audio.onInputBuffer = { buffer in
            recognizer.append(buffer) // no-op unless a recognition turn is active
        }
        if mode == .realtime {
            let realtime = realtime
            audio.onRealtimePCM = { data in
                realtime.send(RealtimeClientEvent.appendAudio(data))
            }
        } else {
            audio.onRealtimePCM = nil
        }
        audio.onInputLevel = { [weak self] decibels, milliseconds in
            DispatchQueue.main.async {
                MainActor.assumeIsolated { self?.handleInputLevel(decibels: decibels, milliseconds: milliseconds) }
            }
        }
        audio.onOutputLevel = { [weak self] level in
            DispatchQueue.main.async {
                MainActor.assumeIsolated { self?.outputLevel = Double(level) }
            }
        }
        audio.onPlaybackDrained = { [weak self] in
            DispatchQueue.main.async {
                MainActor.assumeIsolated { self?.handlePlaybackDrained() }
            }
        }
        audio.onConfigurationChange = { [weak self] in
            DispatchQueue.main.async {
                MainActor.assumeIsolated { self?.restartAudio() }
            }
        }
        recognizer.onUpdate = { [weak self] update in
            DispatchQueue.main.async {
                MainActor.assumeIsolated { self?.handleRecognition(update) }
            }
        }
        recognizer.onError = { [weak self] error in
            DispatchQueue.main.async {
                MainActor.assumeIsolated { self?.handleRecognitionError(error) }
            }
        }
    }

    private func configureSpeechOutput() {
        let voice = settings.voice
        speech.englishVoiceIdentifier = voice.englishVoiceIdentifier
        speech.chineseVoiceIdentifier = voice.chineseVoiceIdentifier
        speech.rateMultiplier = voice.speechRate
        speech.engine = .system
        if voice.speechEngine == .provider, let speechProfile = SettingsStore.shared.profile(for: .speech) {
            speech.engine = .provider(speechProfile, SettingsStore.shared.credentials(for: speechProfile))
        }
        speech.onFinished = { [weak self] in self?.handleSpeechFinished() }
        speech.onError = { [weak self] error in
            self?.addNotice(error.localizedDescription)
        }
    }

    private func handleInputLevel(decibels: Float, milliseconds: Double) {
        guard isActive else { return }
        let normalized = Double(AudioLevel.normalized(decibels: decibels))
        inputLevel = normalized
        levelHistory.push(normalized)
        if mode == .realtime { return }

        switch phase {
        case .listening, .awaitingConfirmation:
            guard recognizer.isActive else { return }
            let event = vad.process(decibels: decibels, frameDurationMs: milliseconds)
            if vad.isSpeaking { lastSpeechAt = .now }
            if event == .speechStarted {
                PerformanceMonitor.shared.mark(.speechStarted)
            }
            if event == .speechEnded, !liveTranscript.isEmpty {
                endUserTurn()
            }
        case .speaking, .thinking, .executingTool:
            guard settings.voice.bargeIn, !interrupted, currentToolName == nil, speech.isSpeaking, audio.hasPendingPlayback else {
                bargeInMilliseconds = 0
                return
            }
            // Echo cancellation removes most of Omni's own voice; require a
            // clearly louder, sustained signal before treating it as speech.
            let threshold = max(vad.noiseFloorDB + 24, -32)
            if decibels > threshold {
                bargeInMilliseconds += milliseconds
                if bargeInMilliseconds >= 350 { bargeIn() }
            } else {
                bargeInMilliseconds = 0
            }
        default:
            break
        }
    }

    private func handlePlaybackDrained() {
        if mode == .realtime {
            if phase == .speaking { setPhase(.listening) }
            return
        }
        speech.playbackDrained()
    }

    private func restartAudio() {
        guard isActive, !interrupted else { return }
        logger.info("Audio configuration changed; restarting engine")
        let wasListening = recognizer.isActive
        recognizer.cancel()
        speech.stop()
        do {
            try audio.start(captureMicrophone: true)
            routeDescription = audioSession.currentRouteDescription
            if mode == .universal, wasListening || phase == .listening {
                beginListening(turnMode)
            }
        } catch {
            Task { await fail(String(localized: "The audio route changed and the microphone could not restart.")) }
        }
    }

    private func handleAudioSessionEvent(_ event: AudioSessionController.Event) {
        guard isActive else { return }
        switch event {
        case .interruptionBegan:
            interrupted = true
            recognizer.cancel()
            speech.stop()
            audio.stop()
            micActive = false
            liveActivity.update { $0.micActive = false; $0.detail = String(localized: "Paused") }
        case .interruptionEnded(let shouldResume):
            interrupted = false
            guard shouldResume else {
                Task { await stop(reason: .completed) }
                return
            }
            do {
                try audioSession.activateForConversation()
                try audio.start(captureMicrophone: true)
                micActive = true
                if mode == .universal { beginListening(turnMode) }
            } catch {
                Task { await fail(String(localized: "Audio could not resume after the interruption.")) }
            }
        case .routeChanged(let reason):
            routeDescription = audioSession.currentRouteDescription
            if reason == .oldDeviceUnavailable || reason == .newDeviceAvailable {
                // The engine posts a configuration change if it needs a restart.
                logger.info("Route changed: \(self.routeDescription, privacy: .public)")
            }
        case .mediaServicesReset:
            Task { await fail(String(localized: "The audio system was reset. Start Omni again.")) }
        }
    }

    private func startTimers() {
        timerTask?.cancel()
        timerTask = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(1))
                guard let self, self.isActive else { return }
                self.checkTimeouts()
            }
        }
    }

    private func checkTimeouts() {
        let privacy = settings.privacy
        if Date.now.timeIntervalSince(startedAt) > privacy.maxSessionMinutes * 60 {
            Task { await stop(reason: .timeout) }
            return
        }
        let idle = Date.now.timeIntervalSince(lastSpeechAt)
        switch phase {
        case .listening where liveTranscript.isEmpty && idle > privacy.idleTimeoutSeconds:
            Task { await stop(reason: .timeout) }
        case .awaitingConfirmation where recognizer.isActive && idle > privacy.idleTimeoutSeconds:
            ConfirmationCenter.shared.resolve(false)
        default:
            break
        }
    }

    // MARK: Universal mode: listening

    private func beginListening(_ mode: TurnMode, resetIdle: Bool = true) {
        guard isActive, self.mode == .universal, !interrupted else { return }
        turnMode = mode
        liveTranscript = ""
        awaitingFinalTranscript = false
        vad.reset()
        bargeInMilliseconds = 0
        do {
            try recognizer.startTurn(
                localeIdentifier: settings.voice.recognitionLocale,
                preferOnDevice: settings.voice.preferOnDeviceRecognition,
                contextualStrings: ["Omni"] + settings.shortcutTools.map(\.shortcutName)
            )
        } catch {
            Task { await fail(error.localizedDescription) }
            return
        }
        micActive = true
        if resetIdle { lastSpeechAt = .now }
        PerformanceMonitor.shared.mark(.firstMicBuffer)
        if settings.voice.feedbackTones { Haptics.listening() }
        setPhase(mode == .confirmation ? .awaitingConfirmation : .listening,
                 detail: mode == .confirmation ? ConfirmationCenter.shared.pending?.prompt : String(localized: "Listening…"))
    }

    private func handleRecognition(_ update: SpeechRecognizerService.Update) {
        guard isActive, mode == .universal else { return }
        if !update.text.isEmpty {
            if liveTranscript.isEmpty { PerformanceMonitor.shared.mark(.firstTranscript) }
            liveTranscript = update.text
            lastSpeechAt = .now
            if settings.island.showTranscript, phase == .listening {
                liveActivity.update { $0.detail = String(update.text.suffix(90)) }
            }
        }
        if update.isFinal {
            completeUserTurn(update.text.isEmpty ? liveTranscript : update.text)
        }
    }

    private func handleRecognitionError(_ error: Error) {
        guard isActive, mode == .universal, recognizer.isActive || awaitingFinalTranscript else { return }
        if !liveTranscript.isEmpty {
            completeUserTurn(liveTranscript)
        } else {
            logger.error("Recognition failed: \(error.localizedDescription, privacy: .public)")
            addNotice(String(localized: "Speech recognition stopped: \(error.localizedDescription)"))
            let id = sessionID
            Task { [weak self] in
                guard let self, self.isActive, self.sessionID == id else { return }
                await self.fail(String(localized: "Speech recognition could not start for \(self.settings.voice.recognitionLocale). Try changing the listening language or turning off Prefer on-device recognition."))
            }
        }
    }

    /// End of the user's speech (silence detected): ask the recognizer for its final result.
    private func endUserTurn() {
        guard recognizer.isActive, !awaitingFinalTranscript else { return }
        awaitingFinalTranscript = true
        PerformanceMonitor.shared.mark(.speechEnded)
        recognizer.finishTurn()
        setPhase(.thinking, detail: settings.island.showTranscript ? String(liveTranscript.suffix(90)) : nil)
        finalTranscriptTimeout?.cancel()
        finalTranscriptTimeout = Task { [weak self] in
            try? await Task.sleep(for: .milliseconds(1200))
            guard let self, !Task.isCancelled, self.awaitingFinalTranscript else { return }
            self.completeUserTurn(self.liveTranscript)
        }
    }

    private func completeUserTurn(_ rawText: String) {
        finalTranscriptTimeout?.cancel()
        awaitingFinalTranscript = false
        recognizer.cancel()
        let text = rawText.trimmingCharacters(in: .whitespacesAndNewlines)
        liveTranscript = ""
        guard isActive else { return }
        guard !text.isEmpty else {
            beginListening(turnMode, resetIdle: false)
            return
        }

        if turnMode == .confirmation {
            handleSpokenConfirmation(text)
            return
        }
        if Self.isStopPhrase(text) {
            Task { await stop(reason: .userStopped) }
            return
        }
        entries.append(TranscriptEntry(role: .user, text: text))
        runAgentTurn(text)
    }

    static func isStopPhrase(_ text: String) -> Bool {
        let normalized = text.lowercased().trimmingCharacters(in: .punctuationCharacters.union(.whitespaces))
        return ["stop", "cancel", "never mind", "nevermind", "goodbye", "bye", "that's all", "停止", "取消", "不用了", "再見", "結束"].contains(normalized)
    }

    /// Typed input from the voice screen's keyboard (text fallback).
    func submitTyped(_ text: String) {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard isActive, !trimmed.isEmpty else { return }
        if mode == .realtime {
            entries.append(TranscriptEntry(role: .user, text: trimmed))
            realtimeTranscript.append(.user(trimmed))
            realtime.send(RealtimeClientEvent.userText(trimmed))
            realtime.send(RealtimeClientEvent.createResponse())
            setPhase(.thinking)
            return
        }
        recognizer.cancel()
        speech.stop()
        if ConfirmationCenter.shared.pending != nil {
            handleSpokenConfirmation(trimmed)
            return
        }
        agentTask?.cancel()
        entries.append(TranscriptEntry(role: .user, text: trimmed))
        runAgentTurn(trimmed)
    }

    // MARK: Universal mode: thinking, tools, speaking

    private func runAgentTurn(_ text: String) {
        guard let profile = self.profile else { return }
        if conversationTitle.isEmpty { conversationTitle = text }
        let engine = AssistantRuntime.engine(for: profile)
        let foreground = AssistantRuntime.isForeground
        let prompt = AssistantRuntime.systemPrompt(mode: .voice, foreground: foreground)
        let userMessage = LLMMessage.user(text)
        let window = ConversationWindow.trim(history, maxMessages: 30, maxCharacters: 24_000)
        let context = ToolInvocationContext(sessionID: sessionID, isForeground: foreground, localeIdentifier: settings.voice.recognitionLocale)
        let tainted = contextTainted

        pendingUserMessage = userMessage
        segmenter = SentenceSegmenter()
        assistantDraft = ""
        plan = nil
        firstAudioMarked = false
        speech.onFirstAudio = { [weak self] in self?.markFirstAudio() }
        agentRunning = true
        setPhase(.thinking, detail: settings.island.showTranscript ? String(text.prefix(90)) : nil)
        PerformanceMonitor.shared.mark(.requestSent)

        agentTask?.cancel()
        agentTask = Task { [weak self] in
            let stream = ToolApprovals.$handler.withValue(InteractiveConfirmationHandler()) {
                engine.run(systemPrompt: prompt, history: window, userMessage: userMessage, context: context, contextIsTainted: tainted)
            }
            do {
                for try await event in stream {
                    guard let self, !Task.isCancelled else { return }
                    self.handleAgentEvent(event, profile: profile)
                }
            } catch {
                guard let self, !Task.isCancelled else { return }
                self.handleAgentError(error)
            }
        }
    }

    private func handleAgentEvent(_ event: AgentEvent, profile: ProviderProfile) {
        switch event {
        case .modelRequestStarted:
            if phase != .speaking { setPhase(.thinking) }
        case .textDelta(let text):
            PerformanceMonitor.shared.mark(.firstToken)
            assistantDraft += text
            for sentence in segmenter.append(text) { say(sentence) }
        case .reasoningDelta:
            break
        case .confirmationRequired:
            // Spoken and shown via ConfirmationCenter.onRequest.
            break
        case .toolStarted(let callID, _, let displayName):
            for sentence in segmenter.finish() { say(sentence) }
            segmenter = SentenceSegmenter()
            currentToolName = displayName
            entries.append(TranscriptEntry(role: .tool, text: displayName, toolStatus: nil, toolCallID: callID))
            setPhase(.executingTool, detail: displayName)
        case .toolFinished(let record):
            if let index = entries.lastIndex(where: { $0.toolCallID == record.id }) {
                entries[index].toolStatus = record.status
                entries[index].text = record.summary.isEmpty ? record.displayName : record.summary
            }
            currentToolName = nil
            liveActivity.update {
                $0.toolName = nil
                $0.detail = String(record.summary.prefix(90))
            }
        case .planUpdated(let newPlan):
            plan = newPlan
            liveActivity.update {
                $0.stepCount = newPlan.steps.count
                $0.stepIndex = min(newPlan.steps.count, newPlan.completedCount + 1)
            }
        case .usage:
            break
        case .finished(let result):
            agentRunning = false
            for sentence in segmenter.finish() { say(sentence) }
            let newMessages = [pendingUserMessage].compactMap { $0 } + result.newMessages
            history += newMessages
            pendingUserMessage = nil
            contextTainted = result.contextIsTainted
            if !result.finalText.isEmpty {
                entries.append(TranscriptEntry(role: .assistant, text: result.finalText))
            }
            assistantDraft = ""
            PersistenceController.shared.append(newMessages, to: conversationID, title: conversationTitle, mode: "voice", modelName: profile.displayModel)
            PersistenceController.shared.log(result.toolRecords, sessionID: sessionID, source: "voice")
            if result.finalText.isEmpty, !speech.isSpeaking {
                let fallback = result.stopCause == .roundLimit
                    ? String(localized: "I couldn't finish that within the step limit.")
                    : String(localized: "Done.")
                say(fallback)
            }
            if !speech.isSpeaking { afterReply() }
        }
    }

    private func handleAgentError(_ error: Error) {
        agentRunning = false
        if case ProviderError.cancelled = error { return }
        let message = (error as? LocalizedError)?.errorDescription ?? error.localizedDescription
        logger.error("Agent error: \(message, privacy: .public)")
        if let pending = pendingUserMessage {
            history.append(pending)
            if !assistantDraft.isEmpty { history.append(.assistant(assistantDraft)) }
            pendingUserMessage = nil
        }
        addNotice(message)
        errorMessage = message
        Haptics.error()
        speech.stop()
        say(String(localized: "Sorry, something went wrong: \(String(message.prefix(140)))"))
    }

    private func say(_ sentence: String) {
        guard isActive else { return }
        speech.enqueue(sentence)
        if settings.island.showTranscript {
            liveActivity.update { $0.detail = String(sentence.prefix(90)) }
        }
    }

    private func markFirstAudio() {
        guard !firstAudioMarked else { return }
        firstAudioMarked = true
        PerformanceMonitor.shared.mark(.firstAudioOut)
        if phase != .awaitingConfirmation { setPhase(.speaking) }
    }

    private func handleSpeechFinished() {
        guard isActive, mode == .universal else { return }
        if ConfirmationCenter.shared.pending != nil {
            beginListening(.confirmation)
        } else if !agentRunning {
            afterReply()
        } else if let tool = currentToolName {
            setPhase(.executingTool, detail: tool)
        } else {
            setPhase(.thinking)
        }
    }

    private func afterReply() {
        guard isActive, !interrupted else { return }
        if settings.voice.continuousConversation {
            let id = sessionID
            Task { [weak self] in
                try? await Task.sleep(for: .milliseconds(220))
                guard let self, self.isActive, self.sessionID == id, !self.interrupted,
                      !self.agentRunning, !self.speech.isSpeaking, !self.recognizer.isActive,
                      ConfirmationCenter.shared.pending == nil else { return }
                self.beginListening(.normal)
            }
        } else {
            Task { await stop(reason: .completed) }
        }
    }

    var canInterruptReply: Bool {
        isActive && mode == .universal && !interrupted && speech.isSpeaking && currentToolName == nil
    }

    func interruptReply() {
        if canInterruptReply { bargeIn() }
    }

    /// The user started talking while Omni was speaking.
    private func bargeIn() {
        bargeInMilliseconds = 0
        speech.stop()
        if ConfirmationCenter.shared.pending != nil {
            beginListening(.confirmation)
            return
        }
        // Stop generating unless a tool is running (its effect must be reported).
        if agentRunning, currentToolName == nil {
            agentTask?.cancel()
            agentTask = nil
            agentRunning = false
            if let pending = pendingUserMessage {
                history.append(pending)
                if !assistantDraft.isEmpty { history.append(.assistant(assistantDraft + " …")) }
                pendingUserMessage = nil
            }
        }
        let id = sessionID
        Task { [weak self] in
            try? await Task.sleep(for: .milliseconds(220))
            guard let self, self.isActive, self.sessionID == id, !self.interrupted,
                  !self.speech.isSpeaking, !self.recognizer.isActive else { return }
            self.beginListening(.normal)
        }
    }

    // MARK: Confirmations

    private func handleConfirmationRequest(_ request: ConfirmationRequest) {
        guard isActive else { return }
        confirmationAttempts = 0
        setPhase(.awaitingConfirmation, detail: request.prompt)
        if mode == .realtime {
            // Shown on screen; the realtime model's transcript of "yes"/"no" also answers it.
            return
        }
        recognizer.cancel()
        speech.stop()
        let question = request.prompt + " " + String(localized: "Should I go ahead?")
        say(question)
        if !speech.isSpeaking { beginListening(.confirmation) }
    }

    private func handleSpokenConfirmation(_ text: String) {
        guard ConfirmationCenter.shared.pending != nil else {
            if mode == .universal { beginListening(.normal) }
            return
        }
        switch SpokenConfirmation.classify(text) {
        case .yes:
            ConfirmationCenter.shared.resolve(true)
            setPhase(.executingTool, detail: currentToolName)
        case .no:
            ConfirmationCenter.shared.resolve(false)
            setPhase(.thinking)
        case .unclear:
            confirmationAttempts += 1
            if confirmationAttempts >= 2 {
                ConfirmationCenter.shared.resolve(false)
                setPhase(.thinking)
            } else if mode == .universal {
                say(String(localized: "Please say yes or no."))
            }
        }
    }

    /// Tap on the confirmation card.
    func answerConfirmation(_ approved: Bool) {
        recognizer.cancel()
        speech.stop()
        ConfirmationCenter.shared.resolve(approved)
        setPhase(approved ? .executingTool : .thinking, detail: approved ? currentToolName : nil)
    }

    // MARK: Realtime mode

    private func startRealtime(profile: ProviderProfile) {
        let registry = AssistantRuntime.registry()
        let foreground = AssistantRuntime.isForeground
        let context = ToolInvocationContext(sessionID: sessionID, isForeground: foreground, localeIdentifier: settings.voice.recognitionLocale)
        let executor = ToolCallExecutor(
            registry: registry,
            configuration: AgentConfiguration(),
            confirmationHandler: InteractiveConfirmationHandler(),
            context: context,
            emit: { [weak self] event in
                DispatchQueue.main.async {
                    MainActor.assumeIsolated { self?.handleRealtimeToolEvent(event) }
                }
            }
        )
        realtimeExecutor = executor
        let stream: AsyncStream<RealtimeServerEvent>
        do {
            stream = try realtime.connect(profile: profile, credentials: SettingsStore.shared.credentials(for: profile))
        } catch {
            Task { await fail(error.localizedDescription) }
            return
        }
        let configuration = RealtimeSessionConfiguration(
            instructions: AssistantRuntime.systemPrompt(mode: .voice, foreground: foreground),
            voice: profile.voiceName,
            tools: profile.supportsTools ? executor.offeredTools() : [],
            transcriptionModel: profile.transcriptionModelID,
            turnDetection: .serverVAD(threshold: 0.5, prefixPaddingMs: 300, silenceDurationMs: Int(settings.voice.endOfTurnSilenceMs)),
            protocolVersion: profile.realtimeProtocol
        )
        realtime.send(RealtimeClientEvent.sessionUpdate(configuration))
        micActive = true
        setPhase(.listening, detail: String(localized: "Listening…"))
        PerformanceMonitor.shared.mark(.requestSent)

        realtimeTask = Task { [weak self] in
            for await event in stream {
                guard let self, !Task.isCancelled else { return }
                self.handleRealtime(event, profile: profile)
            }
            guard let self, !Task.isCancelled, self.isActive else { return }
            await self.fail(self.errorMessage ?? String(localized: "The realtime connection closed."))
        }
    }

    private func handleRealtime(_ event: RealtimeServerEvent, profile: ProviderProfile) {
        guard isActive else { return }
        switch event {
        case .sessionReady:
            PerformanceMonitor.shared.mark(.firstMicBuffer)
        case .speechStarted:
            lastSpeechAt = .now
            PerformanceMonitor.shared.mark(.speechStarted)
            if audio.hasPendingPlayback {
                // Barge-in: tell the server how much of its answer was heard.
                if let item = currentAudioItemID {
                    let played = max(0, audio.playedFrames - audioItemStartFrame)
                    realtime.send(RealtimeClientEvent.truncate(itemID: item, audioEndMs: Int(played / 24)))
                }
                audio.stopPlayback()
                currentAudioItemID = nil
            }
            if phase != .awaitingConfirmation { setPhase(.listening) }
        case .speechStopped:
            lastSpeechAt = .now
            PerformanceMonitor.shared.mark(.speechEnded)
            if phase != .awaitingConfirmation { setPhase(.thinking) }
        case .userTranscript(let text):
            let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !trimmed.isEmpty else { return }
            entries.append(TranscriptEntry(role: .user, text: trimmed))
            realtimeTranscript.append(.user(trimmed))
            if conversationTitle.isEmpty { conversationTitle = trimmed }
            if ConfirmationCenter.shared.pending != nil {
                handleSpokenConfirmation(trimmed)
            } else if Self.isStopPhrase(trimmed) {
                Task { await stop(reason: .userStopped) }
            }
        case .responseStarted:
            realtimeResponseHadCalls = false
            if ConfirmationCenter.shared.pending != nil {
                // Don't let the model talk over a pending approval.
                realtime.send(RealtimeClientEvent.cancelResponse())
            }
        case .audioDelta(let itemID, let pcm):
            if itemID != currentAudioItemID {
                currentAudioItemID = itemID
                audioItemStartFrame = audio.totalScheduledFrames
            }
            audio.schedulePCM16(pcm)
            if !firstAudioMarked {
                firstAudioMarked = true
                PerformanceMonitor.shared.mark(.firstToken)
                PerformanceMonitor.shared.mark(.firstAudioOut)
            }
            if phase != .speaking && phase != .awaitingConfirmation { setPhase(.speaking) }
        case .audioDone:
            break
        case .assistantTranscriptDelta(let text):
            assistantDraft += text
            if settings.island.showTranscript {
                liveActivity.update { $0.detail = String(self.assistantDraft.suffix(90)) }
            }
        case .assistantTranscriptDone(let text):
            let final = text.isEmpty ? assistantDraft : text
            if !final.isEmpty {
                entries.append(TranscriptEntry(role: .assistant, text: final))
                realtimeTranscript.append(.assistant(final))
            }
            assistantDraft = ""
        case .functionCall(let callID, let name, let arguments):
            realtimeResponseHadCalls = true
            setPhase(.executingTool, detail: name)
            guard let executor = realtimeExecutor else { return }
            let realtime = realtime
            let task = Task {
                let call = ToolCall(id: callID, name: name, rawArguments: arguments)
                let result = await ToolApprovals.$handler.withValue(InteractiveConfirmationHandler()) {
                    await executor.execute(call)
                }
                realtime.send(RealtimeClientEvent.functionCallOutput(callID: callID, output: result.content))
            }
            realtimeCallTasks.append(task)
        case .responseDone(_, let usage):
            if let usage, usage.total > 0 {
                PersistenceController.shared.recordUsage(usage, profile: profile)
            }
            if realtimeResponseHadCalls {
                realtimeResponseHadCalls = false
                let tasks = realtimeCallTasks
                realtimeCallTasks.removeAll()
                let realtime = realtime
                Task { [weak self] in
                    for task in tasks { await task.value }
                    guard let self, self.isActive else { return }
                    realtime.send(RealtimeClientEvent.createResponse())
                    self.setPhase(.thinking)
                }
            } else if !audio.hasPendingPlayback, phase != .awaitingConfirmation {
                setPhase(.listening)
            }
        case .error(let message):
            errorMessage = message
            addNotice(message)
        case .ignored:
            break
        }
    }

    private func handleRealtimeToolEvent(_ event: AgentEvent) {
        switch event {
        case .toolStarted(let callID, _, let displayName):
            currentToolName = displayName
            entries.append(TranscriptEntry(role: .tool, text: displayName, toolStatus: nil, toolCallID: callID))
            setPhase(.executingTool, detail: displayName)
        case .toolFinished(let record):
            if let index = entries.lastIndex(where: { $0.toolCallID == record.id }) {
                entries[index].toolStatus = record.status
                entries[index].text = record.summary
            } else {
                entries.append(TranscriptEntry(role: .tool, text: record.summary, toolStatus: record.status, toolCallID: record.id))
            }
            currentToolName = nil
            PersistenceController.shared.log([record], sessionID: sessionID, source: "realtime")
        case .planUpdated(let newPlan):
            plan = newPlan
        default:
            break
        }
    }

    private func saveRealtimeTranscript() {
        guard !realtimeTranscript.isEmpty else { return }
        PersistenceController.shared.append(realtimeTranscript, to: conversationID, title: conversationTitle.isEmpty ? String(localized: "Voice conversation") : conversationTitle, mode: "realtime", modelName: modelName)
        realtimeTranscript = []
    }

    // MARK: Phase + Live Activity

    private func setPhase(_ newPhase: AssistantPhase, detail: String? = nil) {
        phase = newPhase
        let mic = micActive && (newPhase == .listening || newPhase == .awaitingConfirmation || mode == .realtime)
        let levels = levelHistory.quantized
        let tool = currentToolName
        let showDetail = settings.island.showTranscript || newPhase == .executingTool || newPhase == .awaitingConfirmation || newPhase.isTerminal
        liveActivity.update { state in
            state.phase = newPhase
            state.micActive = mic
            state.levels = levels
            state.toolName = newPhase == .executingTool ? tool : nil
            if let detail, showDetail { state.detail = String(detail.prefix(90)) }
        }
    }

    private func addNotice(_ text: String) {
        entries.append(TranscriptEntry(role: .notice, text: text))
    }
}
