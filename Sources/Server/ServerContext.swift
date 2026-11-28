import Foundation

/// Everything a connection needs, captured once when the server starts.
struct ServerContext {
    let documentsDirectory: URL
    let incomingDirectory: URL
    let deviceName: String
    let webPage: Data
    /// (uploadID, displayName, bytesReceived, totalBytes) — called on a background queue.
    let onProgress: (UUID, String, Int64, Int64?) -> Void
    /// (uploadID, savedFileURLs) — called on a background queue when an upload ends,
    /// successfully or not.
    let onFinished: (UUID, [URL]) -> Void
}
