import Foundation
import Network

/// Handles one TCP connection: reads a request, routes it and sends one response
/// (`Connection: close`). Uploads are streamed chunk by chunk to disk.
final class HTTPConnection {
    var onClose: (() -> Void)?

    private let connection: NWConnection
    private let context: ServerContext
    private let queue = DispatchQueue(label: "com.personal.lanfiletransfer.connection")

    private var headerBuffer = Data()
    private var isClosed = false

    // Upload state
    private var parser: MultipartStreamParser?
    private let uploadID = UUID()
    private var uploadInProgress = false
    private var expectedBodyLength: Int64?
    private var bodyBytesReceived: Int64 = 0
    private var preferredFileName: String?
    private var usedPreferredName = false
    private var savedFiles: [URL] = []
    private var lastProgressReport: CFAbsoluteTime = 0

    private static let maxHeaderBytes = 64 * 1024
    private static let receiveChunkBytes = 1024 * 1024
    private static let headerTerminator = Data("\r\n\r\n".utf8)

    init(connection: NWConnection, context: ServerContext) {
        self.connection = connection
        self.context = context
    }

    func start() {
        connection.stateUpdateHandler = { [weak self] state in
            switch state {
            case .failed, .cancelled:
                self?.connectionDidClose()
            default:
                break
            }
        }
        connection.start(queue: queue)
        receiveHead()
    }

    func cancel() {
        queue.async {
            self.connection.cancel()
        }
    }

    // MARK: - Lifecycle

    private func connectionDidClose() {
        guard !isClosed else { return }
        isClosed = true
        if uploadInProgress {
            abortUpload()
        }
        connection.stateUpdateHandler = nil
        let closeHandler = onClose
        onClose = nil
        closeHandler?()
    }

    private func abortUpload() {
        guard uploadInProgress else { return }
        uploadInProgress = false
        parser?.abort()
        parser = nil
        // Files that were completely received before the failure are kept.
        context.onFinished(uploadID, savedFiles)
    }

    // MARK: - Request head

    private func receiveHead() {
        connection.receive(minimumIncompleteLength: 1, maximumLength: 64 * 1024) { [weak self] data, _, isComplete, error in
            guard let self = self, !self.isClosed else { return }
            if let data = data, !data.isEmpty {
                self.headerBuffer.append(data)
            }
            if let range = self.headerBuffer.range(of: HTTPConnection.headerTerminator) {
                let head = self.headerBuffer.subdata(in: self.headerBuffer.startIndex..<range.lowerBound)
                let remainder = self.headerBuffer.subdata(in: range.upperBound..<self.headerBuffer.endIndex)
                self.headerBuffer = Data()
                self.handleRequest(head: head, initialBody: remainder)
            } else if self.headerBuffer.count > HTTPConnection.maxHeaderBytes {
                self.sendError(status: 431, message: "Request header fields too large")
            } else if error != nil || isComplete {
                self.connection.cancel()
            } else {
                self.receiveHead()
            }
        }
    }

    private func handleRequest(head: Data, initialBody: Data) {
        guard let request = HTTPRequest(head: head) else {
            sendError(status: 400, message: "Bad request")
            return
        }

        switch (request.method, request.path) {
        case ("GET", "/"), ("GET", "/index.html"):
            sendResponse(status: 200, contentType: "text/html; charset=utf-8", body: context.webPage)
        case ("GET", "/api/info"):
            let info: [String: Any] = [
                "deviceName": context.deviceName,
                "freeBytes": DiskSpace.availableBytes() ?? -1
            ]
            sendJSON(status: 200, object: info)
        case ("POST", "/upload"):
            beginUpload(request: request, initialBody: initialBody)
        case ("GET", "/favicon.ico"):
            sendResponse(status: 204, contentType: "text/plain", body: Data())
        case ("OPTIONS", _):
            sendResponse(status: 204, contentType: "text/plain", body: Data(), extraHeaders: [("Allow", "GET, POST, OPTIONS")])
        default:
            if request.method == "GET" {
                sendError(status: 404, message: "Not found")
            } else {
                sendError(status: 405, message: "Method not allowed")
            }
        }
    }

    // MARK: - Upload

    private func beginUpload(request: HTTPRequest, initialBody: Data) {
        guard let contentType = request.headers["content-type"],
              contentType.lowercased().hasPrefix("multipart/form-data"),
              let boundary = HeaderParameters.parse(contentType)["boundary"],
              !boundary.isEmpty, boundary.count <= 200 else {
            sendError(status: 400, message: "Expected multipart/form-data")
            return
        }

        if let transferEncoding = request.headers["transfer-encoding"],
           transferEncoding.lowercased().contains("chunked") {
            sendError(status: 411, message: "Content-Length required")
            return
        }

        if let lengthText = request.headers["content-length"] {
            guard let length = Int64(lengthText), length >= 0 else {
                sendError(status: 400, message: "Invalid Content-Length")
                return
            }
            expectedBodyLength = length
            if let free = DiskSpace.availableBytes(), length > free {
                sendError(status: 507, message: "Not enough free space on the iPhone")
                return
            }
        }

        if request.headers["expect"]?.lowercased() == "100-continue" {
            connection.send(content: Data("HTTP/1.1 100 Continue\r\n\r\n".utf8),
                            completion: .contentProcessed { _ in })
        }

        if let name = request.query["name"], !name.isEmpty {
            // The web page also sends the name URL-encoded, which guarantees correct
            // UTF-8 decoding no matter how the browser encodes the multipart header.
            preferredFileName = name
        }

        parser = MultipartStreamParser(boundary: boundary, temporaryDirectory: context.incomingDirectory)
        uploadInProgress = true
        reportProgress(force: true)

        guard consumeBody(initialBody) else { return }
        continueReceivingBody()
    }

    private var isBodyComplete: Bool {
        if let expected = expectedBodyLength {
            return bodyBytesReceived >= expected
        }
        return parser?.isFinished ?? false
    }

    private func continueReceivingBody() {
        if isBodyComplete {
            completeUpload()
            return
        }
        connection.receive(minimumIncompleteLength: 1, maximumLength: HTTPConnection.receiveChunkBytes) { [weak self] data, _, isComplete, error in
            guard let self = self, !self.isClosed, self.uploadInProgress else { return }
            if let data = data, !data.isEmpty {
                guard self.consumeBody(data) else { return }
            }
            if self.isBodyComplete {
                self.completeUpload()
                return
            }
            if error != nil || isComplete {
                // Client went away mid-upload: discard the partial file.
                self.abortUpload()
                self.connection.cancel()
                return
            }
            self.continueReceivingBody()
        }
    }

    /// Feeds bytes to the parser. Returns false if the upload failed (a response was sent).
    private func consumeBody(_ data: Data) -> Bool {
        guard let parser = parser else { return false }
        var chunk = data
        if let expected = expectedBodyLength {
            let remaining = expected - bodyBytesReceived
            if remaining <= 0 { return true }
            if Int64(chunk.count) > remaining {
                chunk = chunk.prefix(Int(remaining))
            }
        }
        if chunk.isEmpty { return true }
        bodyBytesReceived += Int64(chunk.count)

        do {
            try parser.append(chunk)
            try storeCompletedFiles()
        } catch {
            failUpload(error)
            return false
        }
        reportProgress(force: false)
        return true
    }

    private func storeCompletedFiles() throws {
        guard let parser = parser else { return }
        for part in parser.takeCompletedFiles() {
            var name = part.fileName
            if !usedPreferredName, let preferred = preferredFileName {
                name = preferred
                usedPreferredName = true
            }
            let destination = try FileNaming.moveIntoPlace(part.temporaryURL,
                                                           preferredName: name,
                                                           directory: context.documentsDirectory)
            savedFiles.append(destination)
        }
    }

    private func completeUpload() {
        guard let parser = parser else { return }
        guard parser.isFinished else {
            failUpload(MultipartError.malformed)
            return
        }
        do {
            try storeCompletedFiles()
        } catch {
            failUpload(error)
            return
        }
        reportProgress(force: true)
        uploadInProgress = false
        self.parser = nil
        context.onFinished(uploadID, savedFiles)
        let names = savedFiles.map { $0.lastPathComponent }
        sendJSON(status: 200, object: ["ok": true, "files": names])
    }

    private func failUpload(_ error: Error) {
        abortUpload()
        let nsError = error as NSError
        let outOfSpace = (nsError.domain == NSCocoaErrorDomain && nsError.code == NSFileWriteOutOfSpaceError)
            || (nsError.domain == NSPOSIXErrorDomain && nsError.code == Int(ENOSPC))
        if outOfSpace {
            sendError(status: 507, message: "Not enough free space on the iPhone")
        } else if error is MultipartError {
            sendError(status: 400, message: error.localizedDescription)
        } else {
            sendError(status: 500, message: error.localizedDescription)
        }
    }

    private func reportProgress(force: Bool) {
        let now = CFAbsoluteTimeGetCurrent()
        guard force || now - lastProgressReport >= 0.2 else { return }
        lastProgressReport = now
        let name = preferredFileName ?? parser?.currentFileName ?? ""
        context.onProgress(uploadID, name, bodyBytesReceived, expectedBodyLength)
    }

    // MARK: - Responses

    private func sendJSON(status: Int, object: [String: Any]) {
        let body = (try? JSONSerialization.data(withJSONObject: object, options: [])) ?? Data("{}".utf8)
        sendResponse(status: status, contentType: "application/json; charset=utf-8", body: body)
    }

    private func sendError(status: Int, message: String) {
        sendJSON(status: status, object: ["ok": false, "error": message])
    }

    private func sendResponse(status: Int,
                              contentType: String,
                              body: Data,
                              extraHeaders: [(String, String)] = []) {
        var head = "HTTP/1.1 \(status) \(HTTPConnection.reasonPhrase(for: status))\r\n"
        head += "Content-Type: \(contentType)\r\n"
        head += "Content-Length: \(body.count)\r\n"
        head += "Cache-Control: no-store\r\n"
        head += "X-Content-Type-Options: nosniff\r\n"
        head += "Connection: close\r\n"
        for (name, value) in extraHeaders {
            head += "\(name): \(value)\r\n"
        }
        head += "\r\n"

        var payload = Data(head.utf8)
        payload.append(body)
        let connection = self.connection
        connection.send(content: payload,
                        contentContext: .finalMessage,
                        isComplete: true,
                        completion: .contentProcessed { _ in
                            // cancel() closes gracefully after the queued data is sent.
                            connection.cancel()
                        })
    }

    private static func reasonPhrase(for status: Int) -> String {
        switch status {
        case 100: return "Continue"
        case 200: return "OK"
        case 204: return "No Content"
        case 400: return "Bad Request"
        case 404: return "Not Found"
        case 405: return "Method Not Allowed"
        case 411: return "Length Required"
        case 431: return "Request Header Fields Too Large"
        case 500: return "Internal Server Error"
        case 507: return "Insufficient Storage"
        default: return "Unknown"
        }
    }
}
