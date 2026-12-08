import OmniKit
import SwiftUI

/// The dedicated minimal voice scene (Path B). Opens straight into listening.
struct VoiceSessionView: View {
    @Environment(AssistantCoordinator.self) private var coordinator
    @Environment(SettingsStore.self) private var settings
    @State private var showKeyboard = false
    @State private var typed = ""
    @FocusState private var fieldFocused: Bool

    private var voice: VoiceSessionController { coordinator.voice }
    private var theme: OmniTheme { settings.settings.island.theme }

    var body: some View {
        ZStack {
            background
            VStack(spacing: 0) {
                header
                Spacer(minLength: 12)
                AuroraWaveformView(level: voice.phase == .speaking ? voice.outputLevel : voice.inputLevel, phase: voice.phase, theme: theme)
                    .frame(height: 220)
                    .padding(.horizontal, 8)
                statusLine
                transcript
                if let plan = voice.plan, plan.steps.count > 1 {
                    PlanView(plan: plan).padding(.horizontal, 20).padding(.bottom, 8)
                }
                controls
            }
            if let request = ConfirmationCenter.shared.pending {
                VStack {
                    Spacer()
                    ConfirmationCard(request: request) { approved in voice.answerConfirmation(approved) }
                        .padding(16)
                        .padding(.bottom, 90)
                }
                .transition(.move(edge: .bottom).combined(with: .opacity))
            }
        }
        .animation(.spring(duration: 0.35), value: ConfirmationCenter.shared.pending?.id)
        .preferredColorScheme(.dark)
        .onAppear { PerformanceMonitor.shared.mark(.uiPresented) }
        .sensoryFeedback(.impact(weight: .light), trigger: voice.phase)
    }

    private var background: some View {
        ZStack {
            Color.black
            RadialGradient(colors: [theme.primary.opacity(0.35), .clear], center: .bottom, startRadius: 20, endRadius: 520)
            RadialGradient(colors: [theme.secondary.opacity(0.22), .clear], center: .top, startRadius: 10, endRadius: 420)
        }
        .ignoresSafeArea()
    }

    private var header: some View {
        HStack(spacing: 10) {
            OmniOrbGlyph(theme: theme, phase: voice.phase, showsSymbol: false)
                .frame(width: 28, height: 28)
            VStack(alignment: .leading, spacing: 1) {
                Text(voice.modelName.isEmpty ? "Omni" : voice.modelName)
                    .font(.subheadline.weight(.semibold))
                    .lineLimit(1)
                HStack(spacing: 6) {
                    Text(voice.mode.title)
                    if !voice.routeDescription.isEmpty {
                        Text("·")
                        Text(voice.routeDescription).lineLimit(1)
                    }
                }
                .font(.caption)
                .foregroundStyle(.secondary)
            }
            Spacer()
            if voice.micActive {
                Label("Mic on", systemImage: "mic.fill")
                    .labelStyle(.iconOnly)
                    .foregroundStyle(.orange)
                    .padding(8)
                    .background(.orange.opacity(0.15), in: Circle())
                    .accessibilityLabel(Text("Microphone is on"))
            }
            Button {
                Task { await coordinator.dismissSession() }
            } label: {
                Image(systemName: "xmark")
                    .font(.body.weight(.semibold))
                    .padding(10)
                    .background(.white.opacity(0.1), in: Circle())
            }
            .accessibilityLabel(Text("Close"))
        }
        .padding(.horizontal, 20)
        .padding(.top, 12)
    }

    private var statusLine: some View {
        VStack(spacing: 6) {
            HStack(spacing: 6) {
                Image(systemName: voice.phase.symbolName)
                Text(voice.phase.title)
                if let tool = voice.currentToolName, voice.phase == .executingTool {
                    Text("· \(tool)")
                }
            }
            .font(.headline)
            .foregroundStyle(theme.tint(for: voice.phase))
            .contentTransition(.opacity)
            if !voice.liveTranscript.isEmpty {
                Text(voice.liveTranscript)
                    .font(.title3.weight(.medium))
                    .multilineTextAlignment(.center)
                    .padding(.horizontal, 24)
                    .transition(.opacity)
            }
        }
        .padding(.vertical, 8)
    }

    private var transcript: some View {
        ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 10) {
                    ForEach(voice.entries) { entry in
                        row(entry).id(entry.id)
                    }
                    if !voice.assistantDraft.isEmpty {
                        Text(voice.assistantDraft)
                            .foregroundStyle(.white.opacity(0.85))
                            .id("draft")
                    }
                }
                .padding(.horizontal, 20)
                .padding(.vertical, 8)
            }
            .scrollIndicators(.hidden)
            .mask(LinearGradient(colors: [.clear, .black, .black], startPoint: .top, endPoint: .center))
            .onChange(of: voice.entries.count) {
                if let last = voice.entries.last { withAnimation { proxy.scrollTo(last.id, anchor: .bottom) } }
            }
        }
    }

    @ViewBuilder
    private func row(_ entry: TranscriptEntry) -> some View {
        switch entry.role {
        case .user:
            HStack {
                Spacer(minLength: 40)
                Text(entry.text)
                    .padding(.horizontal, 14)
                    .padding(.vertical, 9)
                    .background(theme.primary.opacity(0.28), in: RoundedRectangle(cornerRadius: 18, style: .continuous))
            }
        case .assistant:
            Text(entry.text)
                .foregroundStyle(.white.opacity(0.92))
                .textSelection(.enabled)
        case .tool:
            ToolChip(title: entry.text, status: entry.toolStatus)
        case .notice:
            Label(entry.text, systemImage: "exclamationmark.bubble")
                .font(.footnote)
                .foregroundStyle(.secondary)
        }
    }

    private var controls: some View {
        VStack(spacing: 12) {
            if showKeyboard {
                HStack {
                    TextField("Type a request", text: $typed, axis: .vertical)
                        .textFieldStyle(.plain)
                        .lineLimit(1...4)
                        .focused($fieldFocused)
                        .submitLabel(.send)
                        .onSubmit(sendTyped)
                    Button(action: sendTyped) {
                        Image(systemName: "arrow.up.circle.fill").font(.title2)
                    }
                    .disabled(typed.trimmingCharacters(in: .whitespaces).isEmpty)
                }
                .padding(12)
                .background(.white.opacity(0.08), in: RoundedRectangle(cornerRadius: 18, style: .continuous))
                .padding(.horizontal, 20)
            }
            if voice.canInterruptReply {
                Button("Interrupt reply", systemImage: "hand.raised") { voice.interruptReply() }
                    .buttonStyle(.bordered)
            }
            HStack(spacing: 28) {
                Button {
                    showKeyboard.toggle()
                    fieldFocused = showKeyboard
                } label: {
                    Image(systemName: showKeyboard ? "keyboard.chevron.compact.down" : "keyboard")
                        .font(.title3)
                        .frame(width: 54, height: 54)
                        .background(.white.opacity(0.1), in: Circle())
                }
                .accessibilityLabel(Text("Type instead"))

                if voice.isActive {
                    Button {
                        Task { await coordinator.stopEverything(reason: .userStopped) }
                    } label: {
                        Image(systemName: "stop.fill")
                            .font(.title)
                            .foregroundStyle(.white)
                            .frame(width: 76, height: 76)
                            .background(Circle().fill(.red.gradient))
                    }
                    .accessibilityLabel(Text("Stop"))
                } else {
                    Button {
                        Task { await coordinator.activateVoiceSession(source: .inApp) }
                    } label: {
                        Image(systemName: "mic.fill")
                            .font(.title)
                            .foregroundStyle(.white)
                            .frame(width: 76, height: 76)
                            .background(Circle().fill(theme.linearGradient))
                    }
                    .accessibilityLabel(Text("Start listening"))
                }

                Button {
                    Task {
                        await coordinator.dismissSession()
                        coordinator.presentTextSession()
                    }
                } label: {
                    Image(systemName: "text.bubble")
                        .font(.title3)
                        .frame(width: 54, height: 54)
                        .background(.white.opacity(0.1), in: Circle())
                }
                .accessibilityLabel(Text("Open text chat"))
            }
            .padding(.bottom, 12)
        }
    }

    private func sendTyped() {
        let text = typed
        typed = ""
        if voice.isActive {
            voice.submitTyped(text)
        } else {
            Task {
                await coordinator.dismissSession()
                coordinator.presentTextSession()
                coordinator.text.send(text)
            }
        }
    }
}
