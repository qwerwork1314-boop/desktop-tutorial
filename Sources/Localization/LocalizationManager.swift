import SwiftUI

/// Languages supported by the app UI. Strings live in code (see `L10n`), so there are
/// no bundle lookups that could silently fail in a command-line build.
enum AppLanguage: String, CaseIterable, Identifiable {
    case english = "en"
    case traditionalChinese = "zh-Hant"

    var id: String { rawValue }

    var displayName: String {
        switch self {
        case .english: return "English"
        case .traditionalChinese: return "繁體中文"
        }
    }

    var locale: Locale {
        switch self {
        case .english: return Locale(identifier: "en_US")
        case .traditionalChinese: return Locale(identifier: "zh_Hant_TW")
        }
    }

    var other: AppLanguage {
        self == .english ? .traditionalChinese : .english
    }

    /// Picks the first supported language in the user's system preference list.
    static var systemDefault: AppLanguage {
        for identifier in Locale.preferredLanguages {
            let lower = identifier.lowercased()
            if lower.hasPrefix("zh") { return .traditionalChinese }
            if lower.hasPrefix("en") { return .english }
        }
        return .english
    }
}

final class LocalizationManager: ObservableObject {
    private static let storageKey = "LanTransfer.appLanguage"

    /// Changing this re-renders every view immediately; no restart needed.
    @Published var language: AppLanguage {
        didSet { UserDefaults.standard.set(language.rawValue, forKey: Self.storageKey) }
    }

    init() {
        if let stored = UserDefaults.standard.string(forKey: Self.storageKey),
           let saved = AppLanguage(rawValue: stored) {
            language = saved
        } else {
            language = AppLanguage.systemDefault
        }
    }

    func toggle() {
        language = language.other
    }

    func t(_ key: L10n) -> String {
        key.text(for: language)
    }

    func fileCount(_ count: Int) -> String {
        switch language {
        case .english: return count == 1 ? "1 file" : "\(count) files"
        case .traditionalChinese: return "\(count) 個檔案"
        }
    }

    func portText(_ port: UInt16) -> String {
        switch language {
        case .english: return "Port \(port)"
        case .traditionalChinese: return "連接埠 \(port)"
        }
    }
}

/// Every user-facing string in the app. The exhaustive switch guarantees at compile time
/// that each key has both an English and a Traditional Chinese translation.
enum L10n {
    case appTitle
    case switchLanguage
    case serverRunning
    case serverStopped
    case serverStarting
    case serverFailed
    case startServer
    case stopServer
    case wifiConnected
    case wifiDisconnected
    case wifiWarning
    case hotspotNote
    case localNetworkDenied
    case openSettings
    case keepAwakeNote
    case addressTitle
    case addressHint
    case noAddress
    case copyAddress
    case copied
    case receiving
    case incomingFile
    case receivedFiles
    case noFiles
    case noFilesHint
    case filesAppHint
    case preview
    case share
    case saveToPhotos
    case delete
    case savedToPhotos
    case photoAccessDenied
    case saveFailed
    case ok

    func text(for language: AppLanguage) -> String {
        let pair: (en: String, zh: String)
        switch self {
        case .appTitle:
            pair = ("LAN Transfer", "區網傳輸")
        case .switchLanguage:
            pair = ("Switch Language", "切換語言")
        case .serverRunning:
            pair = ("Server Running", "伺服器執行中")
        case .serverStopped:
            pair = ("Server Stopped", "伺服器已停止")
        case .serverStarting:
            pair = ("Starting…", "正在啟動…")
        case .serverFailed:
            pair = ("Server Error", "伺服器錯誤")
        case .startServer:
            pair = ("Start Transfer Server", "啟動傳輸伺服器")
        case .stopServer:
            pair = ("Stop Server", "停止伺服器")
        case .wifiConnected:
            pair = ("Wi-Fi Connected", "已連接 Wi-Fi")
        case .wifiDisconnected:
            pair = ("Not Connected to Wi-Fi", "未連接 Wi-Fi")
        case .wifiWarning:
            pair = ("Connect your iPhone and your computer to the same Wi-Fi network.",
                    "請將 iPhone 與電腦連接到同一個 Wi-Fi 網路。")
        case .hotspotNote:
            pair = ("Personal Hotspot detected. A computer joined to this iPhone's hotspot can use the address below.",
                    "偵測到個人熱點。已連接此 iPhone 熱點的電腦可以使用下方網址。")
        case .localNetworkDenied:
            pair = ("Local Network access is turned off, so computers can't connect. Turn it on in Settings.",
                    "「區域網路」權限已關閉，電腦將無法連線。請到「設定」中開啟。")
        case .openSettings:
            pair = ("Open Settings", "開啟設定")
        case .keepAwakeNote:
            pair = ("Auto-Lock is paused while the server is running. Keep this app open during transfers.",
                    "伺服器執行期間會暫停自動鎖定。傳輸時請保持此 App 開啟。")
        case .addressTitle:
            pair = ("Open on Your Computer", "在電腦上開啟")
        case .addressHint:
            pair = ("Type this address into a browser (Chrome, Edge, Safari or Firefox) on a computer on the same network, or scan the QR code.",
                    "在同一網路中的電腦瀏覽器（Chrome、Edge、Safari 或 Firefox）輸入此網址，或掃描 QR 碼。")
        case .noAddress:
            pair = ("No local network address found. Check your Wi-Fi connection.",
                    "找不到區域網路位址，請檢查 Wi-Fi 連線。")
        case .copyAddress:
            pair = ("Copy Address", "複製網址")
        case .copied:
            pair = ("Copied", "已複製")
        case .receiving:
            pair = ("Receiving", "正在接收")
        case .incomingFile:
            pair = ("Incoming file", "正在接收檔案")
        case .receivedFiles:
            pair = ("Received Files", "已接收的檔案")
        case .noFiles:
            pair = ("No Files Yet", "尚無檔案")
        case .noFilesHint:
            pair = ("Files you upload from your computer will appear here.",
                    "從電腦上傳的檔案會顯示在這裡。")
        case .filesAppHint:
            pair = ("Files are also available in the Files app → On My iPhone → LAN Transfer. Swipe a file for more actions.",
                    "也可以在「檔案」App →「我的 iPhone」→「區網傳輸」中瀏覽。滑動檔案可執行更多操作。")
        case .preview:
            pair = ("Preview", "預覽")
        case .share:
            pair = ("Share", "分享")
        case .saveToPhotos:
            pair = ("Save to Photos", "儲存到照片")
        case .delete:
            pair = ("Delete", "刪除")
        case .savedToPhotos:
            pair = ("Saved to Photos.", "已儲存到照片。")
        case .photoAccessDenied:
            pair = ("Photo Library access is denied. Allow it in Settings to save photos and videos.",
                    "照片圖庫存取權限被拒。請到「設定」中允許，以儲存照片與影片。")
        case .saveFailed:
            pair = ("Couldn't save to Photos.", "無法儲存到照片。")
        case .ok:
            pair = ("OK", "好")
        }
        return language == .english ? pair.en : pair.zh
    }
}
