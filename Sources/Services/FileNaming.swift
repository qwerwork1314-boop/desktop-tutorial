import Foundation

/// Filename cleanup and collision-free placement of received files.
enum FileNaming {
    private static let lock = NSLock()
    private static let maxNameBytes = 240
    private static let compoundExtensions = [".tar.gz", ".tar.bz2", ".tar.xz", ".tar.zst"]

    /// Makes a client-supplied filename safe to store, keeping Unicode
    /// (e.g. Traditional Chinese) intact.
    static func sanitize(_ raw: String) -> String {
        // macOS browsers may send decomposed (NFD) Unicode; store the composed (NFC) form.
        var name = raw.precomposedStringWithCanonicalMapping

        // Some browsers send a full client path; keep only the last component.
        if let last = name.components(separatedBy: CharacterSet(charactersIn: "/\\")).last {
            name = last
        }

        var scalars = String.UnicodeScalarView()
        for scalar in name.unicodeScalars {
            if scalar.properties.generalCategory == .control { continue }
            if scalar == ":" {
                scalars.append("_")
            } else {
                scalars.append(scalar)
            }
        }
        name = String(scalars).trimmingCharacters(in: .whitespacesAndNewlines)

        // Names starting with "." would be hidden from the Files app and the in-app list.
        if name.hasPrefix(".") {
            name = "_" + name.dropFirst()
        }

        if name.isEmpty {
            let formatter = DateFormatter()
            formatter.locale = Locale(identifier: "en_US_POSIX")
            formatter.dateFormat = "yyyyMMdd-HHmmss"
            name = "file-\(formatter.string(from: Date()))"
        }

        if name.utf8.count > maxNameBytes {
            let parts = splitName(name)
            let ext = parts.ext.utf8.count <= 24 ? parts.ext : ""
            let base = ext.isEmpty ? name : parts.base
            name = truncate(base, maxBytes: maxNameBytes - ext.utf8.count) + ext
        }
        return name
    }

    /// Moves a fully received temporary file into `directory`. If a file with the same
    /// name exists, a counter is appended: "photo.jpg" → "photo (1).jpg" → "photo (2).jpg".
    static func moveIntoPlace(_ source: URL, preferredName: String, directory: URL) throws -> URL {
        let clean = sanitize(preferredName)
        let parts = splitName(clean)
        let fileManager = FileManager.default

        lock.lock()
        defer { lock.unlock() }

        var counter = 0
        while counter < 10_000 {
            let candidate = counter == 0 ? clean : "\(parts.base) (\(counter))\(parts.ext)"
            let destination = directory.appendingPathComponent(candidate, isDirectory: false)
            if !fileManager.fileExists(atPath: destination.path) {
                do {
                    try fileManager.moveItem(at: source, to: destination)
                    return destination
                } catch {
                    if !fileManager.fileExists(atPath: destination.path) {
                        throw error
                    }
                }
            }
            counter += 1
        }
        throw CocoaError(.fileWriteFileExists)
    }

    /// Splits "archive.tar.gz" into ("archive", ".tar.gz") and "photo.jpg" into ("photo", ".jpg").
    static func splitName(_ name: String) -> (base: String, ext: String) {
        let lower = name.lowercased()
        for compound in compoundExtensions where lower.hasSuffix(compound) && name.count > compound.count {
            let index = name.index(name.endIndex, offsetBy: -compound.count)
            return (String(name[..<index]), String(name[index...]))
        }
        let nsName = name as NSString
        let ext = nsName.pathExtension
        let base = nsName.deletingPathExtension
        guard !ext.isEmpty, !base.isEmpty else { return (name, "") }
        return (base, "." + ext)
    }

    private static func truncate(_ text: String, maxBytes: Int) -> String {
        var result = ""
        var used = 0
        for character in text {
            let size = String(character).utf8.count
            if used + size > maxBytes { break }
            result.append(character)
            used += size
        }
        return result
    }
}

enum DiskSpace {
    /// Free space available for user-initiated storage, in bytes.
    static func availableBytes() -> Int64? {
        let url = URL(fileURLWithPath: NSHomeDirectory(), isDirectory: true)
        guard let values = try? url.resourceValues(forKeys: [.volumeAvailableCapacityForImportantUsageKey]) else {
            return nil
        }
        return values.volumeAvailableCapacityForImportantUsage
    }
}
