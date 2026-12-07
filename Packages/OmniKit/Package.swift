// swift-tools-version: 6.0
import PackageDescription

// OmniKit is Omni's platform-independent core: AI provider protocols, the
// tool-calling agent engine, safety policies, the Shortcuts bridge model, the
// realtime-voice wire protocol and audio math. It has no UIKit/SwiftUI
// dependency, so its tests also run on Linux (see .github/workflows/ios.yml).
let package = Package(
    name: "OmniKit",
    platforms: [
        .iOS("26.0"),
        .macOS("15.0"),
    ],
    products: [
        .library(name: "OmniKit", targets: ["OmniKit"]),
    ],
    targets: [
        .target(name: "OmniKit"),
        .testTarget(name: "OmniKitTests", dependencies: ["OmniKit"]),
    ]
)
