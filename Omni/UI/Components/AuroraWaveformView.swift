import SwiftUI

/// Omni's foreground visual: layered luminous ribbons that react to the
/// real microphone / speech level. Rendered with Canvas at display rate only
/// while visible (TimelineView pauses offscreen).
struct AuroraWaveformView: View {
    var level: Double
    var phase: AssistantPhase
    var theme: OmniTheme

    @State private var smoothed: Double = 0

    var body: some View {
        TimelineView(.animation(minimumInterval: 1.0 / 60.0)) { timeline in
            let time = timeline.date.timeIntervalSinceReferenceDate
            Canvas { context, size in
                draw(in: &context, size: size, time: time)
            }
        }
        .onChange(of: level) { _, newValue in
            withAnimation(.easeOut(duration: 0.12)) { smoothed = newValue }
        }
        .accessibilityLabel(Text(phase.title))
        .accessibilityAddTraits(.updatesFrequently)
    }

    private var energy: Double {
        switch phase {
        case .listening, .awaitingConfirmation: 0.18 + smoothed * 1.1
        case .speaking: 0.25 + smoothed * 1.2
        case .thinking, .executingTool: 0.32
        case .starting: 0.2
        default: 0.08
        }
    }

    private func draw(in context: inout GraphicsContext, size: CGSize, time: Double) {
        let colors = theme.colors
        let midY = size.height / 2
        let width = size.width
        let amplitude = min(size.height * 0.42, 140) * energy
        let speed: Double = phase == .thinking || phase == .executingTool ? 2.4 : 1.4

        context.blendMode = .plusLighter
        for (index, color) in colors.enumerated() {
            let offset = Double(index) * 1.7
            let frequency = 1.2 + Double(index) * 0.35
            var path = Path()
            let steps = 90
            for step in 0...steps {
                let x = width * Double(step) / Double(steps)
                let progress = Double(step) / Double(steps)
                // Taper the ends so the ribbon floats in the middle.
                let envelope = sin(progress * .pi)
                let wave = sin(progress * .pi * 2 * frequency + time * speed + offset)
                    + 0.45 * sin(progress * .pi * 5.3 * frequency - time * speed * 1.3 + offset * 0.5)
                let y = midY + wave * amplitude * envelope * (1 - Double(index) * 0.12)
                if step == 0 { path.move(to: CGPoint(x: x, y: y)) } else { path.addLine(to: CGPoint(x: x, y: y)) }
            }
            context.drawLayer { layer in
                layer.addFilter(.blur(radius: 10))
                layer.stroke(path, with: .color(color.opacity(0.55)), style: StrokeStyle(lineWidth: 10, lineCap: .round))
            }
            context.stroke(path, with: .color(color.opacity(0.95)), style: StrokeStyle(lineWidth: 2.2, lineCap: .round))
        }
    }
}

/// Large circular start button with a breathing glow.
struct OrbButton: View {
    var theme: OmniTheme
    var phase: AssistantPhase
    var action: () -> Void

    @State private var breathe = false

    var body: some View {
        Button(action: action) {
            ZStack {
                Circle()
                    .fill(theme.angularGradient)
                    .blur(radius: breathe ? 34 : 24)
                    .opacity(0.7)
                    .scaleEffect(breathe ? 1.08 : 0.94)
                Circle()
                    .fill(.black.opacity(0.55))
                    .overlay(Circle().strokeBorder(theme.angularGradient, lineWidth: 2))
                OmniOrbGlyph(theme: theme, phase: phase, showsSymbol: true)
                    .padding(26)
            }
            .frame(width: 180, height: 180)
            .contentShape(Circle())
        }
        .buttonStyle(.plain)
        .onAppear {
            withAnimation(.easeInOut(duration: 2.4).repeatForever(autoreverses: true)) { breathe = true }
        }
        .accessibilityLabel(Text("Start voice session"))
    }
}

/// Small capsule showing a tool's progress.
struct ToolChip: View {
    var title: String
    var status: ToolExecutionRecordStatusView.Status?

    var body: some View {
        HStack(spacing: 6) {
            ToolExecutionRecordStatusView(status: status)
            Text(title)
                .font(.footnote.weight(.medium))
                .lineLimit(2)
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 6)
        .background(.ultraThinMaterial, in: Capsule())
    }
}
