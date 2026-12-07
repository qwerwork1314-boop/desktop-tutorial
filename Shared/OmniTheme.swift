import SwiftUI

/// Omni's visual identity: a luminous, multicolor "aurora" palette.
enum OmniTheme: String, CaseIterable, Codable, Identifiable, Sendable {
    case aurora
    case ocean
    case ember
    case mono

    var id: String { rawValue }

    var displayName: LocalizedStringResource {
        switch self {
        case .aurora: "Aurora"
        case .ocean: "Ocean"
        case .ember: "Ember"
        case .mono: "Graphite"
        }
    }

    /// Gradient stops, ordered for a left-to-right sweep.
    var colors: [Color] {
        switch self {
        case .aurora:
            [Color(red: 0.31, green: 0.55, blue: 1.00),
             Color(red: 0.62, green: 0.36, blue: 1.00),
             Color(red: 1.00, green: 0.37, blue: 0.64),
             Color(red: 1.00, green: 0.66, blue: 0.29),
             Color(red: 0.28, green: 0.90, blue: 0.82)]
        case .ocean:
            [Color(red: 0.10, green: 0.45, blue: 0.95),
             Color(red: 0.14, green: 0.76, blue: 0.98),
             Color(red: 0.30, green: 0.95, blue: 0.80),
             Color(red: 0.45, green: 0.55, blue: 1.00)]
        case .ember:
            [Color(red: 1.00, green: 0.30, blue: 0.25),
             Color(red: 1.00, green: 0.55, blue: 0.20),
             Color(red: 1.00, green: 0.80, blue: 0.35),
             Color(red: 0.95, green: 0.35, blue: 0.60)]
        case .mono:
            [Color(white: 0.95), Color(white: 0.70), Color(white: 0.85), Color(white: 0.60)]
        }
    }

    var primary: Color { colors[0] }
    var secondary: Color { colors[min(2, colors.count - 1)] }

    var linearGradient: LinearGradient {
        LinearGradient(colors: colors, startPoint: .leading, endPoint: .trailing)
    }

    var angularGradient: AngularGradient {
        AngularGradient(colors: colors + [colors[0]], center: .center)
    }

    /// Color used to communicate a phase in small glyphs.
    func tint(for phase: AssistantPhase) -> Color {
        switch phase {
        case .failed: .red
        case .awaitingConfirmation: .orange
        case .completed: .green
        case .cancelled: .gray
        default: primary
        }
    }
}
