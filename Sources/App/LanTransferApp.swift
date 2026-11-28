import SwiftUI

@main
struct LanTransferApp: App {
    @StateObject private var localization: LocalizationManager
    @StateObject private var fileStore: FileStore
    @StateObject private var networkMonitor: NetworkMonitor
    @StateObject private var serverManager: ServerManager

    init() {
        let store = FileStore()
        _localization = StateObject(wrappedValue: LocalizationManager())
        _fileStore = StateObject(wrappedValue: store)
        _networkMonitor = StateObject(wrappedValue: NetworkMonitor())
        _serverManager = StateObject(wrappedValue: ServerManager(fileStore: store))
    }

    var body: some Scene {
        WindowGroup {
            ContentView()
                .environmentObject(localization)
                .environmentObject(fileStore)
                .environmentObject(networkMonitor)
                .environmentObject(serverManager)
                .environment(\.locale, localization.language.locale)
        }
    }
}
