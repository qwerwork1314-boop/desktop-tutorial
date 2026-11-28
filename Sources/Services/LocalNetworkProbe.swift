import Foundation
import Network

/// Browsing for a Bonjour service makes iOS show the Local Network permission prompt
/// right away, and tells us if the user has denied it (kDNSServiceErr_PolicyDenied).
final class LocalNetworkProbe {
    /// Called on the main thread. `true` means Local Network access is denied.
    var onStatusChange: ((Bool) -> Void)?

    private var browser: NWBrowser?
    private static let policyDeniedCode: Int32 = -65570

    func start() {
        guard browser == nil else { return }
        let parameters = NWParameters()
        parameters.includePeerToPeer = false
        let newBrowser = NWBrowser(for: .bonjour(type: "_http._tcp", domain: nil), using: parameters)
        newBrowser.stateUpdateHandler = { [weak self] state in
            switch state {
            case .ready:
                self?.onStatusChange?(false)
            case .waiting(let error), .failed(let error):
                if case .dns(let code) = error, code == LocalNetworkProbe.policyDeniedCode {
                    self?.onStatusChange?(true)
                }
            default:
                break
            }
        }
        newBrowser.browseResultsChangedHandler = { _, _ in }
        browser = newBrowser
        newBrowser.start(queue: .main)
    }

    func stop() {
        browser?.cancel()
        browser = nil
    }
}
