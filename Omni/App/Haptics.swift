import UIKit

/// Haptic feedback, prepared ahead of time so activation feels instant.
@MainActor
enum Haptics {
    private static let impact = UIImpactFeedbackGenerator(style: .medium)
    private static let soft = UIImpactFeedbackGenerator(style: .soft)
    private static let notification = UINotificationFeedbackGenerator()

    static func prepare() {
        impact.prepare()
        notification.prepare()
    }

    static func activation() { impact.impactOccurred(intensity: 0.9) }
    static func listening() { soft.impactOccurred(intensity: 0.6) }
    static func success() { notification.notificationOccurred(.success) }
    static func warning() { notification.notificationOccurred(.warning) }
    static func error() { notification.notificationOccurred(.error) }
    static func stop() { soft.impactOccurred(intensity: 0.4) }
}
