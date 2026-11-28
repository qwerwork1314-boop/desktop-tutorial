import Foundation
import UniformTypeIdentifiers

struct ReceivedFile: Identifiable, Hashable {
    let url: URL
    let name: String
    let size: Int64
    let date: Date

    var id: URL { url }

    var contentType: UTType? {
        UTType(filenameExtension: url.pathExtension)
    }

    var isImage: Bool {
        contentType?.conforms(to: .image) ?? false
    }

    var isVideo: Bool {
        contentType?.conforms(to: .movie) ?? false
    }

    var canSaveToPhotos: Bool {
        isImage || isVideo
    }
}

/// Lists the files in the app's Documents folder and keeps the list fresh by watching
/// the folder (uploads, deletions and changes made from the Files app).
final class FileStore: ObservableObject {
    @Published private(set) var files: [ReceivedFile] = []

    let documentsURL: URL

    private let ioQueue = DispatchQueue(label: "com.personal.lanfiletransfer.file-store")
    private var monitorSource: DispatchSourceFileSystemObject?

    init() {
        documentsURL = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
        reload()
        startMonitoring()
    }

    deinit {
        monitorSource?.cancel()
    }

    func reload() {
        let directory = documentsURL
        ioQueue.async { [weak self] in
            let scanned = Self.scan(directory)
            DispatchQueue.main.async {
                self?.files = scanned
            }
        }
    }

    func delete(_ file: ReceivedFile) {
        try? FileManager.default.removeItem(at: file.url)
        files.removeAll { $0.url == file.url }
    }

    private static func scan(_ directory: URL) -> [ReceivedFile] {
        let keys: [URLResourceKey] = [.isRegularFileKey, .fileSizeKey, .creationDateKey, .contentModificationDateKey]
        guard let urls = try? FileManager.default.contentsOfDirectory(at: directory,
                                                                      includingPropertiesForKeys: keys,
                                                                      options: [.skipsHiddenFiles]) else {
            return []
        }
        let keySet = Set(keys)
        return urls.compactMap { url -> ReceivedFile? in
            guard let values = try? url.resourceValues(forKeys: keySet), values.isRegularFile == true else {
                return nil
            }
            let date = values.creationDate ?? values.contentModificationDate ?? Date()
            return ReceivedFile(url: url,
                                name: url.lastPathComponent,
                                size: Int64(values.fileSize ?? 0),
                                date: date)
        }
        .sorted { $0.date > $1.date }
    }

    private func startMonitoring() {
        let descriptor = open(documentsURL.path, O_EVTONLY)
        guard descriptor >= 0 else { return }
        let source = DispatchSource.makeFileSystemObjectSource(fileDescriptor: descriptor,
                                                               eventMask: [.write, .delete, .rename, .extend],
                                                               queue: ioQueue)
        source.setEventHandler { [weak self] in
            self?.reload()
        }
        source.setCancelHandler {
            close(descriptor)
        }
        source.resume()
        monitorSource = source
    }
}
