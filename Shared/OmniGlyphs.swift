import SwiftUI

/// The Omni orb: a glowing multicolor sphere with the current phase symbol.
/// Static (no timeline) so it can render inside Live Activities.
struct OmniOrbGlyph: View {
    var theme: OmniTheme
    var phase: AssistantPhase
    var showsSymbol: Bool = true

    var body: some View {
        ZStack {
            Circle()
                .fill(theme.angularGradient)
                .blur(radius: 1.5)
            Circle()
                .fill(
                    RadialGradient(
                        colors: [Color.white.opacity(0.85), Color.white.opacity(0.0)],
                        center: UnitPoint(x: 0.35, y: 0.3),
                        startRadius: 0,
                        endRadius: 18
                    )
                )
                .blendMode(.plusLighter)
            if showsSymbol {
                GeometryReader { proxy in
                    let side = min(proxy.size.width, proxy.size.height)
                    Image(systemName: phase.symbolName)
                        .font(.system(size: max(1, side * 0.44), weight: .bold))
                        .foregroundStyle(.white)
                        .shadow(color: .black.opacity(0.35), radius: 1)
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                }
                .accessibilityHidden(true)
            }
        }
        .aspectRatio(1, contentMode: .fit)
        .clipShape(Circle())
        .overlay(
            Circle().strokeBorder(phase == .failed ? Color.red : Color.white.opacity(0.25), lineWidth: 1)
        )
    }
}

/// A row of rounded bars drawn from coarse level samples, colored with the
/// theme gradient. Used in the Dynamic Island and Lock Screen.
struct WaveformBarsGlyph: View {
    var levels: [Double]
    var theme: OmniTheme
    var active: Bool

    var body: some View {
        GeometryReader { proxy in
            let count = max(levels.count, 1)
            let spacing = proxy.size.width * 0.35 / CGFloat(count)
            let barWidth = max(0, min(proxy.size.height, (proxy.size.width - spacing * CGFloat(count - 1)) / CGFloat(count)))
            HStack(alignment: .center, spacing: spacing) {
                ForEach(Array(levels.enumerated()), id: \.offset) { _, level in
                    let clamped = min(max(level, 0.06), 1)
                    Capsule()
                        .frame(width: barWidth, height: max(barWidth, proxy.size.height * clamped))
                }
            }
            .frame(width: proxy.size.width, height: proxy.size.height)
            .foregroundStyle(theme.linearGradient)
            .opacity(active ? 1 : 0.45)
            .clipped()
        }
    }
}
