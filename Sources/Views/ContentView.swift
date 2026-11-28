import SwiftUI
import QuickLook
import UIKit

struct ContentView: View {
    @EnvironmentObject private var l10n: LocalizationManager
    @EnvironmentObject private var fileStore: FileStore
    @EnvironmentObject private var network: NetworkMonitor
    @EnvironmentObject private var server: ServerManager
    @Environment(\.scenePhase) private var scenePhase

    @State private var previewURL: URL?
    @State private var shareFile: ReceivedFile?
    @State private var alertMessage: String?
    @State private var didCopy = false

    var body: some View {
        NavigationStack {
            List {
                statusSection
                if server.isRunning {
                    addressSection
                }
                if !server.transfers.isEmpty {
                    transfersSection
                }
                filesSection
            }
            .listStyle(.insetGrouped)
            .navigationTitle(l10n.t(.appTitle))
            .toolbar {
                ToolbarItem(placement: .navigationBarTrailing) {
                    languageButton
                }
            }
            .refreshable {
                fileStore.reload()
                network.refresh()
            }
        }
        .quickLookPreview($previewURL, in: fileStore.files.map(\.url))
        .sheet(item: $shareFile) { file in
            ShareSheet(items: [file.url])
                .presentationDetents([.medium, .large])
                .ignoresSafeArea()
        }
        .alert(l10n.t(.appTitle), isPresented: alertBinding) {
            Button(l10n.t(.ok), role: .cancel) {}
        } message: {
            Text(alertMessage ?? "")
        }
        .onChange(of: scenePhase) { phase in
            server.handleScenePhase(phase)
            if phase == .active {
                network.refresh()
                fileStore.reload()
            }
        }
    }

    // MARK: - Toolbar

    private var languageButton: some View {
        Button {
            withAnimation(.easeInOut(duration: 0.2)) {
                l10n.toggle()
            }
        } label: {
            HStack(spacing: 4) {
                Image(systemName: "globe")
                Text(l10n.language.other.displayName)
            }
            .font(.subheadline.weight(.semibold))
        }
        .accessibilityLabel(l10n.t(.switchLanguage))
    }

    // MARK: - Status

    private var statusSection: some View {
        Section {
            HStack(spacing: 12) {
                StatusDot(color: statusColor, pulsing: server.isRunning)
                VStack(alignment: .leading, spacing: 2) {
                    Text(statusTitle)
                        .font(.headline)
                    if let detail = statusDetail {
                        Text(detail)
                            .font(.footnote)
                            .foregroundStyle(.secondary)
                    }
                }
                Spacer(minLength: 0)
            }
            .padding(.vertical, 4)

            HStack(alignment: .top, spacing: 12) {
                Image(systemName: network.isWiFiConnected ? "wifi" : "wifi.exclamationmark")
                    .font(.body.weight(.semibold))
                    .foregroundStyle(network.isWiFiConnected ? Color.green : Color.orange)
                    .frame(width: 24)
                VStack(alignment: .leading, spacing: 2) {
                    Text(network.isWiFiConnected ? l10n.t(.wifiConnected) : l10n.t(.wifiDisconnected))
                    if !network.isWiFiConnected {
                        Text(network.isPersonalHotspot ? l10n.t(.hotspotNote) : l10n.t(.wifiWarning))
                            .font(.footnote)
                            .foregroundStyle(network.isPersonalHotspot ? Color.secondary : Color.orange)
                    }
                }
            }

            if server.localNetworkDenied && server.wantsRunning {
                VStack(alignment: .leading, spacing: 8) {
                    Label(l10n.t(.localNetworkDenied), systemImage: "exclamationmark.triangle.fill")
                        .font(.footnote)
                        .foregroundStyle(.orange)
                    Button(l10n.t(.openSettings)) {
                        if let url = URL(string: UIApplication.openSettingsURLString) {
                            UIApplication.shared.open(url)
                        }
                    }
                    .buttonStyle(.bordered)
                    .font(.footnote)
                }
            }

            Button {
                withAnimation {
                    server.toggle()
                }
            } label: {
                Label(server.wantsRunning ? l10n.t(.stopServer) : l10n.t(.startServer),
                      systemImage: server.wantsRunning ? "stop.fill" : "play.fill")
                    .font(.headline)
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 6)
            }
            .buttonStyle(.borderedProminent)
            .tint(server.wantsRunning ? .red : .accentColor)
            .listRowInsets(EdgeInsets(top: 10, leading: 16, bottom: 10, trailing: 16))
        } footer: {
            if server.isRunning {
                Text(l10n.t(.keepAwakeNote))
            }
        }
    }

    private var statusColor: Color {
        switch server.status {
        case .stopped: return .gray
        case .starting: return .orange
        case .running: return .green
        case .failed: return .red
        }
    }

    private var statusTitle: String {
        switch server.status {
        case .stopped: return l10n.t(.serverStopped)
        case .starting: return l10n.t(.serverStarting)
        case .running: return l10n.t(.serverRunning)
        case .failed: return l10n.t(.serverFailed)
        }
    }

    private var statusDetail: String? {
        switch server.status {
        case .running(let port): return l10n.portText(port)
        case .failed(let message): return message
        default: return nil
        }
    }

    // MARK: - Address & QR code

    private var serverURLString: String? {
        guard let ip = network.ipAddress, let port = server.port else { return nil }
        return "http://\(ip):\(port)"
    }

    private var addressSection: some View {
        Section {
            if let urlString = serverURLString {
                VStack(spacing: 16) {
                    Text(urlString)
                        .font(.system(.title3, design: .monospaced).weight(.semibold))
                        .lineLimit(1)
                        .minimumScaleFactor(0.5)
                        .textSelection(.enabled)
                    QRCodeView(text: urlString)
                        .frame(width: 210, height: 210)
                    Button {
                        UIPasteboard.general.string = urlString
                        didCopy = true
                        DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) {
                            didCopy = false
                        }
                    } label: {
                        Label(didCopy ? l10n.t(.copied) : l10n.t(.copyAddress),
                              systemImage: didCopy ? "checkmark" : "doc.on.doc")
                    }
                    .buttonStyle(.bordered)
                    Text(l10n.t(.addressHint))
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                        .multilineTextAlignment(.center)
                }
                .frame(maxWidth: .infinity)
                .padding(.vertical, 12)
            } else {
                Label(l10n.t(.noAddress), systemImage: "exclamationmark.triangle")
                    .foregroundStyle(.orange)
            }
        } header: {
            Text(l10n.t(.addressTitle))
        }
    }

    // MARK: - Active transfers

    private var transfersSection: some View {
        Section {
            ForEach(server.transfers) { transfer in
                VStack(alignment: .leading, spacing: 6) {
                    HStack(spacing: 8) {
                        Image(systemName: "arrow.down.circle.fill")
                            .foregroundStyle(.blue)
                        Text(transfer.name.isEmpty ? l10n.t(.incomingFile) : transfer.name)
                            .lineLimit(1)
                            .truncationMode(.middle)
                        Spacer(minLength: 0)
                    }
                    if let fraction = transfer.fraction {
                        ProgressView(value: fraction)
                    } else {
                        ProgressView()
                            .progressViewStyle(.linear)
                    }
                    HStack {
                        Text(progressText(for: transfer))
                        Spacer()
                        Text(speedText(for: transfer))
                    }
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .monospacedDigit()
                }
                .padding(.vertical, 4)
            }
        } header: {
            Text(l10n.t(.receiving))
        }
    }

    private func progressText(for transfer: ActiveTransfer) -> String {
        let received = ByteCountFormatter.string(fromByteCount: transfer.receivedBytes, countStyle: .file)
        guard let total = transfer.totalBytes else { return received }
        let percent = Int((transfer.fraction ?? 0) * 100)
        return "\(received) / \(ByteCountFormatter.string(fromByteCount: total, countStyle: .file)) · \(percent)%"
    }

    private func speedText(for transfer: ActiveTransfer) -> String {
        let speed = transfer.bytesPerSecond
        guard speed > 0 else { return "" }
        return ByteCountFormatter.string(fromByteCount: Int64(speed), countStyle: .file) + "/s"
    }

    // MARK: - Files

    private var filesSection: some View {
        Section {
            if fileStore.files.isEmpty {
                VStack(spacing: 8) {
                    Image(systemName: "tray")
                        .font(.largeTitle)
                        .foregroundStyle(.secondary)
                    Text(l10n.t(.noFiles))
                        .font(.headline)
                    Text(l10n.t(.noFilesHint))
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                        .multilineTextAlignment(.center)
                }
                .frame(maxWidth: .infinity)
                .padding(.vertical, 24)
            } else {
                ForEach(fileStore.files) { file in
                    FileRow(file: file, locale: l10n.language.locale)
                        .contentShape(Rectangle())
                        .onTapGesture {
                            previewURL = file.url
                        }
                        .swipeActions(edge: .trailing, allowsFullSwipe: true) {
                            Button(role: .destructive) {
                                delete(file)
                            } label: {
                                Label(l10n.t(.delete), systemImage: "trash")
                            }
                            Button {
                                shareFile = file
                            } label: {
                                Label(l10n.t(.share), systemImage: "square.and.arrow.up")
                            }
                            .tint(.blue)
                        }
                        .swipeActions(edge: .leading, allowsFullSwipe: false) {
                            if file.canSaveToPhotos {
                                Button {
                                    saveToPhotos(file)
                                } label: {
                                    Label(l10n.t(.saveToPhotos), systemImage: "photo.on.rectangle.angled")
                                }
                                .tint(.green)
                            }
                        }
                        .contextMenu {
                            Button {
                                previewURL = file.url
                            } label: {
                                Label(l10n.t(.preview), systemImage: "eye")
                            }
                            Button {
                                shareFile = file
                            } label: {
                                Label(l10n.t(.share), systemImage: "square.and.arrow.up")
                            }
                            if file.canSaveToPhotos {
                                Button {
                                    saveToPhotos(file)
                                } label: {
                                    Label(l10n.t(.saveToPhotos), systemImage: "photo.on.rectangle.angled")
                                }
                            }
                            Divider()
                            Button(role: .destructive) {
                                delete(file)
                            } label: {
                                Label(l10n.t(.delete), systemImage: "trash")
                            }
                        }
                }
            }
        } header: {
            HStack {
                Text(l10n.t(.receivedFiles))
                Spacer()
                if !fileStore.files.isEmpty {
                    Text(l10n.fileCount(fileStore.files.count))
                }
            }
        } footer: {
            Text(l10n.t(.filesAppHint))
        }
    }

    // MARK: - Actions

    private var alertBinding: Binding<Bool> {
        Binding(
            get: { alertMessage != nil },
            set: { presented in
                if !presented { alertMessage = nil }
            }
        )
    }

    private func delete(_ file: ReceivedFile) {
        if previewURL == file.url {
            previewURL = nil
        }
        withAnimation {
            fileStore.delete(file)
        }
    }

    private func saveToPhotos(_ file: ReceivedFile) {
        PhotoLibrarySaver.save(file) { outcome in
            switch outcome {
            case .success:
                alertMessage = l10n.t(.savedToPhotos)
            case .denied:
                alertMessage = l10n.t(.photoAccessDenied)
            case .failed(let reason):
                alertMessage = reason.isEmpty ? l10n.t(.saveFailed) : l10n.t(.saveFailed) + "\n" + reason
            }
        }
    }
}
