#if OMNI_HOMEKIT
import Foundation
import HomeKit
import OmniKit

/// HomeKit access. iOS only lets apps control accessories while they are in
/// the foreground, so these tools are foreground-only.
@MainActor
final class HomeAccess: NSObject, HMHomeManagerDelegate {
    static let shared = HomeAccess()

    private var manager: HMHomeManager?
    private var waiters: [CheckedContinuation<Void, Never>] = []
    private var loaded = false

    func homes() async throws -> [HMHome] {
        if manager == nil {
            let manager = HMHomeManager()
            manager.delegate = self
            self.manager = manager
        }
        if !loaded {
            await withCheckedContinuation { continuation in
                waiters.append(continuation)
                Task { [weak self] in
                    try? await Task.sleep(for: .seconds(6))
                    self?.releaseWaiters()
                }
            }
        }
        guard let manager else { return [] }
        if manager.authorizationStatus.contains(.determined), !manager.authorizationStatus.contains(.authorized) {
            throw ToolFailure("Omni has no access to Home. The user can allow it in Settings › Privacy & Security › HomeKit.")
        }
        return manager.homes
    }

    private func releaseWaiters() {
        let pending = waiters
        waiters.removeAll()
        pending.forEach { $0.resume() }
    }

    nonisolated func homeManagerDidUpdateHomes(_ manager: HMHomeManager) {
        MainActor.assumeIsolated {
            loaded = true
            releaseWaiters()
        }
    }

    nonisolated func homeManager(_ manager: HMHomeManager, didUpdate status: HMHomeManagerAuthorizationStatus) {
        MainActor.assumeIsolated {
            if status.contains(.determined) && !status.contains(.authorized) {
                loaded = true
                releaseWaiters()
            }
        }
    }

    // MARK: Lookup

    static let sensitiveServiceTypes: Set<String> = [
        HMServiceTypeLockMechanism, HMServiceTypeGarageDoorOpener, HMServiceTypeSecuritySystem, HMServiceTypeDoor,
    ]

    func findAccessory(named name: String) async throws -> HMAccessory? {
        let all = try await homes().flatMap(\.accessories)
        if let exact = all.first(where: { $0.name.caseInsensitiveCompare(name) == .orderedSame }) { return exact }
        return all.first { $0.name.localizedCaseInsensitiveContains(name) || name.localizedCaseInsensitiveContains($0.name) }
    }

    static func characteristic(_ type: String, in accessory: HMAccessory) -> HMCharacteristic? {
        accessory.services.lazy.flatMap(\.characteristics).first { $0.characteristicType == type && $0.properties.contains(HMCharacteristicPropertyWritable) }
    }

    static func describe(_ accessory: HMAccessory) -> JSONValue {
        let services = accessory.services.filter { $0.isUserInteractive }.map { JSONValue.string($0.localizedDescription) }
        return [
            "name": .string(accessory.name),
            "room": .string(accessory.room?.name ?? ""),
            "reachable": .bool(accessory.isReachable),
            "services": .array(services),
        ]
    }
}

struct HomeTarget {
    let characteristic: HMCharacteristic
    let value: Any
    let accessoryName: String
    let sensitive: Bool
}

extension HomeAccess {
    func summary() async throws -> JSONValue {
        let homes = try await homes()
        return .array(homes.map { home in
            [
                "home": .string(home.name),
                "accessories": .array(home.accessories.prefix(80).map(HomeAccess.describe)),
                "scenes": .array(home.actionSets.map { .string($0.name) }),
            ]
        })
    }

    func resolve(name: String, action: String, value: Double?) async throws -> HomeTarget? {
        guard let accessory = try await findAccessory(named: name) else { return nil }
        let sensitive = accessory.services.contains { HomeAccess.sensitiveServiceTypes.contains($0.serviceType) }
        let pair: (String, Any)?
        switch action {
        case "turn_on": pair = (HMCharacteristicTypePowerState, true)
        case "turn_off": pair = (HMCharacteristicTypePowerState, false)
        case "set_brightness": pair = value.map { (HMCharacteristicTypeBrightness, Int($0.rounded())) }
        case "set_temperature": pair = value.map { (HMCharacteristicTypeTargetTemperature, $0) }
        case "lock": pair = (HMCharacteristicTypeTargetLockMechanismState, HMCharacteristicValueLockMechanismState.secured.rawValue)
        case "unlock": pair = (HMCharacteristicTypeTargetLockMechanismState, HMCharacteristicValueLockMechanismState.unsecured.rawValue)
        case "open": pair = (HMCharacteristicTypeTargetDoorState, HMCharacteristicValueDoorState.open.rawValue)
        case "close": pair = (HMCharacteristicTypeTargetDoorState, HMCharacteristicValueDoorState.closed.rawValue)
        default: pair = nil
        }
        guard let pair, let characteristic = HomeAccess.characteristic(pair.0, in: accessory) else { return nil }
        return HomeTarget(characteristic: characteristic, value: pair.1, accessoryName: accessory.name, sensitive: sensitive)
    }

    func write(_ target: HomeTarget) async throws {
        try await target.characteristic.writeValue(target.value)
    }

    /// Reads the value back from the accessory to verify the change.
    func verify(_ target: HomeTarget) async -> Bool {
        do {
            try await target.characteristic.readValue()
        } catch {
            return false
        }
        return HomeAccess.matches(target.characteristic.value, target.value)
    }

    func runScene(named name: String) async throws -> String? {
        for home in try await homes() {
            if let scene = home.actionSets.first(where: { $0.name.caseInsensitiveCompare(name) == .orderedSame }) {
                try await home.executeActionSet(scene)
                return scene.name
            }
        }
        return nil
    }

    nonisolated static func matches(_ actual: Any?, _ expected: Any) -> Bool {
        switch (actual, expected) {
        case (let a as Bool, let b as Bool): a == b
        case (let a as NSNumber, let b as Bool): a.boolValue == b
        case (let a as NSNumber, let b as Int): abs(a.intValue - b) <= 1
        case (let a as NSNumber, let b as Double): abs(a.doubleValue - b) < 0.6
        default: false
        }
    }
}

struct ListHomeTool: AgentTool {
    let spec = ToolSpec(
        name: "list_home",
        description: "Lists the user's HomeKit accessories (with rooms) and scenes.",
        inputSchema: Schema.object([:])
    )
    let displayName = String(localized: "Home")
    let risk: ToolRisk = .privacy
    let executionContext: ToolExecutionContext = .foregroundOnly

    func execute(arguments: JSONValue, context: ToolInvocationContext) async throws -> ToolOutcome {
        let summary = try await HomeAccess.shared.summary()
        return .success("Read Home configuration", output: ["homes": summary])
    }
}

struct ControlAccessoryTool: AgentTool {
    let spec = ToolSpec(
        name: "control_accessory",
        description: "Controls a HomeKit accessory: turn on/off, set brightness, or set a thermostat temperature. Locks, doors, garage doors and alarms always ask the user first.",
        inputSchema: Schema.object([
            "accessory": Schema.string("Accessory name as listed by list_home", maxLength: 100),
            "action": Schema.enumeration(["turn_on", "turn_off", "set_brightness", "set_temperature", "lock", "unlock", "open", "close"], "What to do"),
            "value": Schema.number("Brightness percent (0–100) or temperature in °C", minimum: 0, maximum: 100),
        ], required: ["accessory", "action"])
    )
    let displayName = String(localized: "Home control")
    let risk: ToolRisk = .safe
    let executionContext: ToolExecutionContext = .foregroundOnly

    func execute(arguments: JSONValue, context: ToolInvocationContext) async throws -> ToolOutcome {
        let name = arguments.string("accessory") ?? ""
        let action = arguments.string("action") ?? ""
        guard let target = try await HomeAccess.shared.resolve(name: name, action: action, value: arguments.double("value")) else {
            return .failure("“\(name)” was not found or does not support “\(action)”.")
        }
        let label = action.replacingOccurrences(of: "_", with: " ")
        if target.sensitive || ["unlock", "open"].contains(action) {
            let approved = await ToolApprovals.confirm(
                toolName: spec.name, displayName: displayName,
                prompt: "\(label.capitalized) \(target.accessoryName)?", risk: .destructive)
            guard approved else { return .failure("The user did not approve this.") }
        }
        try await HomeAccess.shared.write(target)
        let verified = await HomeAccess.shared.verify(target)
        return ToolOutcome(
            status: verified ? .success : .failure,
            output: ["accessory": .string(target.accessoryName), "action": .string(action)],
            summary: verified ? "\(target.accessoryName): \(label)" : "\(target.accessoryName) did not confirm the change",
            verified: verified
        )
    }
}

struct RunSceneTool: AgentTool {
    let spec = ToolSpec(
        name: "run_home_scene",
        description: "Runs a HomeKit scene by name (for example “Good Night”).",
        inputSchema: Schema.object(["scene": Schema.string("Scene name", maxLength: 100)], required: ["scene"])
    )
    let displayName = String(localized: "Scene")
    let risk: ToolRisk = .sensitive
    let executionContext: ToolExecutionContext = .foregroundOnly

    func confirmationPrompt(for arguments: JSONValue) -> String {
        "Run the scene “\(arguments.string("scene") ?? "")”?"
    }

    func execute(arguments: JSONValue, context: ToolInvocationContext) async throws -> ToolOutcome {
        let name = arguments.string("scene") ?? ""
        guard let ran = try await HomeAccess.shared.runScene(named: name) else {
            return .failure("There is no scene named “\(name)”.")
        }
        return .success("Ran “\(ran)”")
    }
}
#endif
