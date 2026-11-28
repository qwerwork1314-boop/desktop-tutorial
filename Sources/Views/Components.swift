import SwiftUI
import UIKit
import CoreImage.CIFilterBuiltins

/// A QR code rendered on a white tile so it stays scannable in Dark Mode.
struct QRCodeView: View {
    let text: String

    var body: some View {
        Group {
            if let image = QRCodeGenerator.image(for: text) {
                Image(uiImage: image)
                    .interpolation(.none)
                    .resizable()
                    .scaledToFit()
            } else {
                Image(systemName: "qrcode")
                    .resizable()
                    .scaledToFit()
                    .foregroundStyle(.black)
            }
        }
        .padding(14)
        .background(Color.white, in: RoundedRectangle(cornerRadius: 18, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 18, style: .continuous)
                .stroke(Color.primary.opacity(0.08), lineWidth: 1)
        )
        .accessibilityLabel(text)
    }
}

enum QRCodeGenerator {
    private static let context = CIContext()
    private static var cache: [String: UIImage] = [:]

    /// Must be called on the main thread (it is only used from SwiftUI views).
    static func image(for text: String) -> UIImage? {
        if let cached = cache[text] { return cached }
        let filter = CIFilter.qrCodeGenerator()
        filter.message = Data(text.utf8)
        filter.correctionLevel = "M"
        guard let output = filter.outputImage else { return nil }
        let scaled = output.transformed(by: CGAffineTransform(scaleX: 12, y: 12))
        guard let cgImage = context.createCGImage(scaled, from: scaled.extent) else { return nil }
        let image = UIImage(cgImage: cgImage)
        cache[text] = image
        return image
    }
}

/// The native iOS share sheet.
struct ShareSheet: UIViewControllerRepresentable {
    let items: [Any]

    func makeUIViewController(context: Context) -> UIActivityViewController {
        UIActivityViewController(activityItems: items, applicationActivities: nil)
    }

    func updateUIViewController(_ uiViewController: UIActivityViewController, context: Context) {}
}

/// Status indicator with a soft pulse while the server is running.
struct StatusDot: View {
    let color: Color
    let pulsing: Bool

    var body: some View {
        ZStack {
            if pulsing {
                PulseRing(color: color)
            }
            Circle()
                .fill(color)
                .frame(width: 12, height: 12)
        }
        .frame(width: 26, height: 26)
    }
}

private struct PulseRing: View {
    let color: Color
    @State private var animate = false

    var body: some View {
        Circle()
            .fill(color.opacity(0.35))
            .frame(width: 26, height: 26)
            .scaleEffect(animate ? 1.0 : 0.45)
            .opacity(animate ? 0 : 1)
            .onAppear {
                withAnimation(.easeOut(duration: 1.5).repeatForever(autoreverses: false)) {
                    animate = true
                }
            }
    }
}
