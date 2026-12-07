import Foundation
import OmniKit
import UIKit

/// Battery, power mode, thermal state, time and locale.
struct DeviceStatusTool: AgentTool {
    let spec = ToolSpec(
        name: "get_device_status",
        description: "Returns the iPhone's battery level and charging state, whether Low Power Mode is on, thermal state, screen brightness, current date/time and locale.",
        inputSchema: Schema.object([:])
    )
    let displayName = String(localized: "Device status")
    let risk: ToolRisk = .safe

    func execute(arguments: JSONValue, context: ToolInvocationContext) async throws -> ToolOutcome {
        let info = await MainActor.run { () -> JSONValue in
            let device = UIDevice.current
            device.isBatteryMonitoringEnabled = true
            let level = device.batteryLevel
            let state: String = switch device.batteryState {
            case .charging: "charging"
            case .full: "full"
            case .unplugged: "unplugged"
            default: "unknown"
            }
            let thermal: String = switch ProcessInfo.processInfo.thermalState {
            case .nominal: "nominal"
            case .fair: "fair"
            case .serious: "serious"
            case .critical: "critical"
            @unknown default: "unknown"
            }
            var output: [String: JSONValue] = [
                "battery_state": .string(state),
                "low_power_mode": .bool(ProcessInfo.processInfo.isLowPowerModeEnabled),
                "thermal_state": .string(thermal),
                "local_time": .string(ToolDates.iso(.now)),
                "time_zone": .string(TimeZone.current.identifier),
                "locale": .string(Locale.current.identifier),
                "system_version": .string(device.systemVersion),
            ]
            if level >= 0 { output["battery_percent"] = .number((Double(level) * 100).rounded()) }
            if let screen = ScreenAccess.currentScreen {
                output["screen_brightness_percent"] = .number((Double(screen.brightness) * 100).rounded())
            }
            return .object(output)
        }
        return .success("Read device status", output: info)
    }
}

@MainActor
enum ScreenAccess {
    static var currentScreen: UIScreen? {
        UIApplication.shared.connectedScenes
            .compactMap { $0 as? UIWindowScene }
            .first { $0.activationState == .foregroundActive }?.screen
            ?? UIApplication.shared.connectedScenes.compactMap { ($0 as? UIWindowScene)?.screen }.first
    }

    /// The view controller to present system sheets from.
    static var topViewController: UIViewController? {
        let scene = UIApplication.shared.connectedScenes
            .compactMap { $0 as? UIWindowScene }
            .first { $0.activationState == .foregroundActive }
        var top = scene?.keyWindow?.rootViewController
        while let presented = top?.presentedViewController { top = presented }
        return top
    }
}

/// Sets display brightness. iOS only allows this while Omni is in the
/// foreground; the system may change it again (auto-brightness, locking).
struct BrightnessTool: AgentTool {
    let spec = ToolSpec(
        name: "set_screen_brightness",
        description: "Sets the screen brightness (0–100 %). Works only while Omni is open. iOS may readjust it with auto-brightness.",
        inputSchema: Schema.object(["percent": Schema.integer("Brightness in percent", minimum: 0, maximum: 100)], required: ["percent"])
    )
    let displayName = String(localized: "Brightness")
    let risk: ToolRisk = .safe
    let executionContext: ToolExecutionContext = .foregroundOnly

    func execute(arguments: JSONValue, context: ToolInvocationContext) async throws -> ToolOutcome {
        guard let percent = arguments.int("percent") else { throw ToolFailure("Missing percent.") }
        let result = await MainActor.run { () -> Double? in
            guard let screen = ScreenAccess.currentScreen else { return nil }
            screen.brightness = CGFloat(percent) / 100
            return Double(screen.brightness) * 100
        }
        guard let actual = result else { return .failure("No active screen is available.") }
        let verified = abs(actual - Double(percent)) < 2
        return ToolOutcome(status: verified ? .success : .failure,
                           output: ["brightness_percent": .number(actual.rounded())],
                           summary: verified ? "Brightness set to \(percent)%" : "Brightness could not be changed",
                           verified: verified)
    }
}

/// Opens a web page in the default browser.
struct OpenWebPageTool: AgentTool {
    let policy: URLSafetyPolicy
    let spec = ToolSpec(
        name: "open_web_page",
        description: "Opens an https web page in the default browser. Only for web addresses the user asked for or that you are certain about.",
        inputSchema: Schema.object(["url": Schema.string("Full https URL", maxLength: 2048)], required: ["url"])
    )
    let displayName = String(localized: "Open web page")
    let risk: ToolRisk = .safe
    let executionContext: ToolExecutionContext = .foregroundOnly

    func execute(arguments: JSONValue, context: ToolInvocationContext) async throws -> ToolOutcome {
        let raw = arguments.string("url") ?? ""
        let url: URL
        switch policy.evaluateWebURL(raw) {
        case .reject(let reason):
            return .failure(reason)
        case .requireConfirmation(let candidate, let reason):
            let approved = await ToolApprovals.confirm(
                toolName: spec.name, displayName: displayName,
                prompt: "\(reason) Open \(candidate.absoluteString)?", risk: .sensitive)
            guard approved else { return .failure("The user did not approve opening this link.") }
            url = candidate
        case .allow(let candidate):
            url = candidate
        }
        let opened = await URLOpener.open(url)
        return opened
            ? .handedOff("Opened \(url.host ?? "the page") in the browser", output: ["url": .string(url.absoluteString)])
            : .failure("iOS could not open the page.")
    }
}

/// Searches the web in the browser with the user's search engine.
struct WebSearchTool: AgentTool {
    let engine: SearchEngine
    let spec = ToolSpec(
        name: "search_web",
        description: "Opens a web search for the query in the browser (the results are shown to the user, not returned to you).",
        inputSchema: Schema.object(["query": Schema.string("Search terms", maxLength: 300)], required: ["query"])
    )
    let displayName = String(localized: "Web search")
    let risk: ToolRisk = .safe
    let executionContext: ToolExecutionContext = .foregroundOnly

    func execute(arguments: JSONValue, context: ToolInvocationContext) async throws -> ToolOutcome {
        guard let query = arguments.string("query"), let url = engine.url(for: query) else { throw ToolFailure("Missing query.") }
        let opened = await URLOpener.open(url)
        return opened ? .handedOff("Searching \(engine.title) for “\(query)”") : .failure("iOS could not open the browser.")
    }
}

/// Opens an app from the user's allowlist (Settings › Apps).
struct OpenAppTool: AgentTool {
    let launchers: [AppLauncher]
    let policy: URLSafetyPolicy

    var spec: ToolSpec {
        let names = launchers.filter(\.isEnabled).map(\.name)
        return ToolSpec(
            name: "open_app",
            description: "Opens one of these apps: \(names.joined(separator: ", ")). Other apps cannot be opened.",
            inputSchema: Schema.object(["app": Schema.enumeration(names.isEmpty ? ["none"] : names, "App name")], required: ["app"])
        )
    }
    let displayName = String(localized: "Open app")
    let risk: ToolRisk = .safe
    let executionContext: ToolExecutionContext = .foregroundOnly

    func execute(arguments: JSONValue, context: ToolInvocationContext) async throws -> ToolOutcome {
        let name = arguments.string("app") ?? ""
        guard let launcher = launchers.first(where: { $0.isEnabled && $0.name.caseInsensitiveCompare(name) == .orderedSame }) else {
            return .failure("“\(name)” is not in Omni's app list.")
        }
        guard case .allow(let url) = policy.evaluateAppURL(launcher.url) else {
            return .failure("The link for \(launcher.name) is not allowed.")
        }
        let installed = await MainActor.run { URLOpener.canOpen(url) }
        guard installed else { return .failure("\(launcher.name) does not seem to be installed (or its link changed).") }
        let opened = await URLOpener.open(url)
        return opened ? .handedOff("Opened \(launcher.name)") : .failure("iOS could not open \(launcher.name).")
    }
}

/// Copies text to the clipboard.
struct CopyTextTool: AgentTool {
    let spec = ToolSpec(
        name: "copy_to_clipboard",
        description: "Copies text to the clipboard so the user can paste it.",
        inputSchema: Schema.object(["text": Schema.string("Text to copy", maxLength: 20000)], required: ["text"])
    )
    let displayName = String(localized: "Copy")
    let risk: ToolRisk = .safe

    func execute(arguments: JSONValue, context: ToolInvocationContext) async throws -> ToolOutcome {
        guard let text = arguments["text"]?.stringValue, !text.isEmpty else { throw ToolFailure("Nothing to copy.") }
        let ok = await MainActor.run { () -> Bool in
            UIPasteboard.general.string = text
            return UIPasteboard.general.hasStrings
        }
        return ok ? .success("Copied \(text.count) characters") : .failure("Could not copy.")
    }
}
