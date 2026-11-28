import Foundation

enum MultipartError: LocalizedError {
    case malformed
    case partHeadersTooLarge

    var errorDescription: String? {
        switch self {
        case .malformed: return "Malformed multipart body"
        case .partHeadersTooLarge: return "Multipart part headers too large"
        }
    }
}

struct ReceivedFilePart {
    let fieldName: String
    let fileName: String
    let temporaryURL: URL
    let byteCount: Int64
}

/// Incremental `multipart/form-data` parser.
///
/// Bytes are fed in arbitrary chunks as they arrive from the socket. File contents are
/// written straight to disk with `FileHandle`, so memory use stays at roughly one network
/// chunk no matter how large the upload is.
final class MultipartStreamParser {
    private enum State {
        case preamble
        case boundaryLineEnd
        case partHeaders
        case partBody
        case finished
    }

    private final class FileSink {
        let fieldName: String
        let fileName: String
        let url: URL
        let handle: FileHandle
        var byteCount: Int64 = 0

        init(fieldName: String, fileName: String, url: URL, handle: FileHandle) {
            self.fieldName = fieldName
            self.fileName = fileName
            self.url = url
            self.handle = handle
        }
    }

    private enum Part {
        case file(FileSink)
        case field(name: String)
        case ignored
    }

    private static let crlf = Data([0x0D, 0x0A])
    private static let headerTerminator = Data([0x0D, 0x0A, 0x0D, 0x0A])
    private static let maxPartHeaderBytes = 16 * 1024
    private static let maxFieldBytes = 64 * 1024

    private let openingBoundary: Data
    private let delimiter: Data
    private let temporaryDirectory: URL

    /// Always zero-based: it is only ever replaced via `subdata(in:)` or `Data()`.
    private var buffer = Data()
    private var state: State = .preamble
    private var currentPart: Part?
    private var fieldData = Data()
    private var completed: [ReceivedFilePart] = []

    private(set) var fields: [String: String] = [:]
    private(set) var currentFileName: String?

    var isFinished: Bool { state == .finished }

    init(boundary: String, temporaryDirectory: URL) {
        openingBoundary = Data("--\(boundary)".utf8)
        delimiter = Data("\r\n--\(boundary)".utf8)
        self.temporaryDirectory = temporaryDirectory
    }

    func append(_ data: Data) throws {
        guard state != .finished, !data.isEmpty else { return }
        buffer.append(data)
        try process()
    }

    /// Returns files that have been completely written since the last call.
    func takeCompletedFiles() -> [ReceivedFilePart] {
        let result = completed
        completed.removeAll()
        return result
    }

    /// Closes and deletes any temporary files that were not handed out yet.
    func abort() {
        if case .file(let sink)? = currentPart {
            try? sink.handle.close()
            try? FileManager.default.removeItem(at: sink.url)
        }
        currentPart = nil
        for part in completed {
            try? FileManager.default.removeItem(at: part.temporaryURL)
        }
        completed.removeAll()
        buffer = Data()
        state = .finished
    }

    // MARK: - State machine

    private func process() throws {
        while true {
            switch state {
            case .preamble:
                if let range = Self.search(openingBoundary, in: buffer) {
                    discard(upTo: range.upperBound)
                    state = .boundaryLineEnd
                } else {
                    let keep = openingBoundary.count - 1
                    if buffer.count > keep {
                        discard(upTo: buffer.count - keep)
                    }
                    return
                }

            case .boundaryLineEnd:
                guard buffer.count >= 2 else { return }
                if buffer[0] == 0x2D && buffer[1] == 0x2D { // "--" closes the body
                    state = .finished
                    buffer = Data()
                    return
                }
                guard let range = Self.search(Self.crlf, in: buffer) else {
                    if buffer.count > 256 { throw MultipartError.malformed }
                    return
                }
                discard(upTo: range.upperBound)
                state = .partHeaders

            case .partHeaders:
                if buffer.count >= 2 && buffer[0] == 0x0D && buffer[1] == 0x0A {
                    discard(upTo: 2)
                    try beginPart(headerBlock: Data())
                    state = .partBody
                    continue
                }
                guard let range = Self.search(Self.headerTerminator, in: buffer) else {
                    if buffer.count > Self.maxPartHeaderBytes { throw MultipartError.partHeadersTooLarge }
                    return
                }
                let headerBlock = buffer.subdata(in: 0..<range.lowerBound)
                discard(upTo: range.upperBound)
                try beginPart(headerBlock: headerBlock)
                state = .partBody

            case .partBody:
                if let range = Self.search(delimiter, in: buffer) {
                    try writeBody(buffer[0..<range.lowerBound])
                    discard(upTo: range.upperBound)
                    try finishPart()
                    state = .boundaryLineEnd
                } else {
                    // Keep a tail that could be the start of a delimiter split across chunks.
                    let keep = delimiter.count - 1
                    if buffer.count > keep {
                        let flushCount = buffer.count - keep
                        try writeBody(buffer[0..<flushCount])
                        discard(upTo: flushCount)
                    }
                    return
                }

            case .finished:
                buffer = Data()
                return
            }
        }
    }

    private func discard(upTo count: Int) {
        if count >= buffer.count {
            buffer = Data()
        } else {
            buffer = buffer.subdata(in: count..<buffer.count)
        }
    }

    private func beginPart(headerBlock: Data) throws {
        let text = String(data: headerBlock, encoding: .utf8)
            ?? String(data: headerBlock, encoding: .isoLatin1)
            ?? ""
        var disposition = ""
        for line in text.components(separatedBy: "\r\n") {
            guard let colon = line.firstIndex(of: ":") else { continue }
            let name = line[..<colon].trimmingCharacters(in: .whitespaces).lowercased()
            if name == "content-disposition" {
                disposition = String(line[line.index(after: colon)...])
            }
        }

        let parameters = HeaderParameters.parse(disposition)
        let fieldName = parameters["name"] ?? ""

        if let fileName = HeaderParameters.fileName(from: parameters) {
            // An empty filename means an <input type="file"> with nothing selected.
            guard !fileName.isEmpty else {
                currentPart = .ignored
                return
            }
            let fileManager = FileManager.default
            try? fileManager.createDirectory(at: temporaryDirectory, withIntermediateDirectories: true)
            let url = temporaryDirectory.appendingPathComponent(UUID().uuidString + ".part", isDirectory: false)
            guard fileManager.createFile(atPath: url.path, contents: nil) else {
                throw CocoaError(.fileWriteUnknown)
            }
            let handle = try FileHandle(forWritingTo: url)
            currentPart = .file(FileSink(fieldName: fieldName, fileName: fileName, url: url, handle: handle))
            currentFileName = fileName
        } else {
            fieldData = Data()
            currentPart = .field(name: fieldName)
        }
    }

    private func writeBody(_ data: Data) throws {
        guard !data.isEmpty, let part = currentPart else { return }
        switch part {
        case .file(let sink):
            try sink.handle.write(contentsOf: data)
            sink.byteCount += Int64(data.count)
        case .field:
            if fieldData.count + data.count <= Self.maxFieldBytes {
                fieldData.append(data)
            }
        case .ignored:
            break
        }
    }

    private func finishPart() throws {
        guard let part = currentPart else { return }
        currentPart = nil
        switch part {
        case .file(let sink):
            try sink.handle.close()
            completed.append(ReceivedFilePart(fieldName: sink.fieldName,
                                              fileName: sink.fileName,
                                              temporaryURL: sink.url,
                                              byteCount: sink.byteCount))
        case .field(let name):
            fields[name] = String(data: fieldData, encoding: .utf8) ?? ""
            fieldData = Data()
        case .ignored:
            break
        }
    }

    /// Fast byte-pattern search using `memmem`.
    private static func search(_ pattern: Data, in data: Data) -> Range<Int>? {
        let patternCount = pattern.count
        guard patternCount > 0, data.count >= patternCount else { return nil }
        return data.withUnsafeBytes { (haystack: UnsafeRawBufferPointer) -> Range<Int>? in
            pattern.withUnsafeBytes { (needle: UnsafeRawBufferPointer) -> Range<Int>? in
                guard let haystackBase = haystack.baseAddress,
                      let needleBase = needle.baseAddress,
                      let match = memmem(haystackBase, haystack.count, needleBase, needle.count) else {
                    return nil
                }
                let offset = haystackBase.distance(to: UnsafeRawPointer(match))
                return offset..<(offset + patternCount)
            }
        }
    }
}
