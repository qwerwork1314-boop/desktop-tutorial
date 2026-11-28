import Foundation
import Network

/// Tracks Wi-Fi connectivity and the iPhone's local IPv4 address.
final class NetworkMonitor: ObservableObject {
    @Published private(set) var isWiFiConnected = false
    @Published private(set) var ipAddress: String?
    @Published private(set) var isPersonalHotspot = false

    private let wifiMonitor = NWPathMonitor(requiredInterfaceType: .wifi)
    private let anyMonitor = NWPathMonitor()
    private let queue = DispatchQueue(label: "com.personal.lanfiletransfer.network-monitor")
    private var wifiPathSatisfied = false

    init() {
        wifiMonitor.pathUpdateHandler = { [weak self] path in
            let satisfied = path.status == .satisfied
            DispatchQueue.main.async {
                self?.wifiPathSatisfied = satisfied
                self?.refresh()
            }
            // DHCP may hand out the address slightly after the path changes.
            DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) {
                self?.refresh()
            }
        }
        anyMonitor.pathUpdateHandler = { [weak self] _ in
            DispatchQueue.main.async {
                self?.refresh()
            }
        }
        wifiMonitor.start(queue: queue)
        anyMonitor.start(queue: queue)
        refresh()
    }

    deinit {
        wifiMonitor.cancel()
        anyMonitor.cancel()
    }

    func refresh() {
        let found = Self.findLocalAddress()
        ipAddress = found?.address
        isPersonalHotspot = found?.isHotspot ?? false
        isWiFiConnected = wifiPathSatisfied || (found?.isWiFi ?? false)
    }

    private struct LocalAddress {
        let address: String
        let priority: Int
        let isWiFi: Bool
        let isHotspot: Bool
    }

    /// Returns the best IPv4 address: Wi-Fi (en0) first, then Personal Hotspot (bridge*),
    /// then other Ethernet-like interfaces.
    private static func findLocalAddress() -> LocalAddress? {
        var listHead: UnsafeMutablePointer<ifaddrs>?
        guard getifaddrs(&listHead) == 0, let first = listHead else { return nil }
        defer { freeifaddrs(listHead) }

        var candidates: [LocalAddress] = []
        var cursor: UnsafeMutablePointer<ifaddrs>? = first
        while let current = cursor {
            let interface = current.pointee
            cursor = interface.ifa_next

            guard let addressPointer = interface.ifa_addr,
                  addressPointer.pointee.sa_family == UInt8(AF_INET) else { continue }
            let flags = interface.ifa_flags
            guard (flags & UInt32(IFF_UP)) != 0, (flags & UInt32(IFF_LOOPBACK)) == 0 else { continue }

            let name = String(cString: interface.ifa_name)
            let priority: Int
            if name == "en0" {
                priority = 0
            } else if name.hasPrefix("bridge") {
                priority = 1
            } else if name.hasPrefix("en") {
                priority = 2
            } else {
                continue
            }

            var host = [CChar](repeating: 0, count: Int(NI_MAXHOST))
            let result = getnameinfo(addressPointer,
                                     socklen_t(addressPointer.pointee.sa_len),
                                     &host,
                                     socklen_t(host.count),
                                     nil,
                                     0,
                                     NI_NUMERICHOST)
            guard result == 0 else { continue }
            let ip = host.withUnsafeBufferPointer { buffer -> String in
                guard let base = buffer.baseAddress else { return "" }
                return String(cString: base)
            }
            guard !ip.isEmpty, !ip.hasPrefix("169.254.") else { continue }

            candidates.append(LocalAddress(address: ip,
                                           priority: priority,
                                           isWiFi: priority == 0,
                                           isHotspot: priority == 1))
        }
        return candidates.min { $0.priority < $1.priority }
    }
}
