import Foundation

/// Turns a stream of model text deltas into speakable chunks as early as
/// possible, so text-to-speech can start before the model finishes (lower
/// time-to-first-audio). Handles English and CJK punctuation.
public struct SentenceSegmenter: Sendable {
    private var buffer = ""
    /// Chunks longer than this are split at a clause boundary (comma, etc.).
    public var softLimit: Int
    /// The first chunk is emitted at a clause boundary once it reaches this
    /// length, to start speaking sooner.
    public var firstChunkMinimum: Int
    private var emittedAny = false

    public init(softLimit: Int = 220, firstChunkMinimum: Int = 40) {
        self.softLimit = softLimit
        self.firstChunkMinimum = firstChunkMinimum
    }

    static let strongTerminators: Set<Character> = [".", "!", "?", "…", "。", "！", "？", "\n"]
    static let clauseBreaks: Set<Character> = [",", ";", ":", "，", "；", "：", "、", "—"]
    static let closingMarks: Set<Character> = ["\"", "'", ")", "]", "”", "’", "」", "』", "）"]
    static let cjkTerminators: Set<Character> = ["。", "！", "？"]

    /// Adds text and returns any chunks that are ready to speak.
    public mutating func append(_ text: String) -> [String] {
        buffer += text
        var chunks: [String] = []
        while let chunk = nextChunk(final: false) {
            chunks.append(chunk)
        }
        return chunks
    }

    /// Returns whatever remains at the end of the response.
    public mutating func finish() -> [String] {
        var chunks: [String] = []
        while let chunk = nextChunk(final: true) { chunks.append(chunk) }
        let rest = buffer.trimmingCharacters(in: .whitespacesAndNewlines)
        buffer = ""
        if !rest.isEmpty { chunks.append(rest) }
        return chunks
    }

    private mutating func nextChunk(final: Bool) -> String? {
        let characters = Array(buffer)
        guard !characters.isEmpty else { return nil }
        var index = 0
        while index < characters.count {
            let c = characters[index]
            if Self.strongTerminators.contains(c) {
                var end = index + 1
                // Include runs like "?!" or "..." and closing quotes/brackets.
                while end < characters.count, Self.strongTerminators.contains(characters[end]) || Self.closingMarks.contains(characters[end]) {
                    end += 1
                }
                let isCJK = Self.cjkTerminators.contains(c) || c == "\n"
                if end == characters.count && !final && !isCJK {
                    // Could be "3." of "3.14" or "Dr." — wait for more text.
                    return nil
                }
                if !isCJK, end < characters.count, !characters[end].isWhitespace {
                    // "3.14", "e.g.x" — not a sentence end.
                    index = end
                    continue
                }
                if c == ".", isLikelyAbbreviation(characters, periodIndex: index) {
                    index = end
                    continue
                }
                if let chunk = take(upTo: end) { return chunk }
                return nextChunk(final: final)
            }
            index += 1
        }
        // No sentence end yet: split long text at a clause boundary.
        let limit = emittedAny ? softLimit : max(firstChunkMinimum, 1)
        if characters.count >= limit, let breakIndex = characters.lastIndex(where: { Self.clauseBreaks.contains($0) }), breakIndex >= limit / 2 {
            return take(upTo: breakIndex + 1)
        }
        if characters.count >= softLimit * 2, let space = characters.lastIndex(where: { $0 == " " }), space > softLimit / 2 {
            return take(upTo: space)
        }
        return nil
    }

    private mutating func take(upTo end: Int) -> String? {
        let characters = Array(buffer)
        let chunk = String(characters[..<end]).trimmingCharacters(in: .whitespacesAndNewlines)
        buffer = String(characters[end...])
        guard !chunk.isEmpty, chunk.contains(where: { $0.isLetter || $0.isNumber }) else { return nil }
        emittedAny = true
        return chunk
    }

    private static let abbreviations: Set<String> = ["mr", "mrs", "ms", "dr", "st", "vs", "etc", "e.g", "i.e", "jr", "sr", "no", "approx", "p.m", "a.m"]

    private func isLikelyAbbreviation(_ characters: [Character], periodIndex: Int) -> Bool {
        var start = periodIndex
        while start > 0, !characters[start - 1].isWhitespace { start -= 1 }
        let word = String(characters[start..<periodIndex]).lowercased()
        return Self.abbreviations.contains(word)
    }
}

/// Prepares model text for speech: removes Markdown, code and link syntax.
public enum SpeechTextSanitizer {
    public static func clean(_ text: String) -> String {
        var s = text
        // Code blocks and inline code.
        s = s.replacingOccurrences(of: "```[\\s\\S]*?```", with: " ", options: .regularExpression)
        s = s.replacingOccurrences(of: "`([^`]*)`", with: "$1", options: .regularExpression)
        // Images and links: keep the label.
        s = s.replacingOccurrences(of: "!\\[([^\\]]*)\\]\\([^)]*\\)", with: "$1", options: .regularExpression)
        s = s.replacingOccurrences(of: "\\[([^\\]]+)\\]\\([^)]*\\)", with: "$1", options: .regularExpression)
        // Bare URLs are not read aloud.
        s = s.replacingOccurrences(of: "https?://\\S+", with: "", options: .regularExpression)
        // Headings, emphasis, list markers, quotes, tables.
        s = s.replacingOccurrences(of: "(?m)^\\s{0,3}#{1,6}\\s*", with: "", options: .regularExpression)
        s = s.replacingOccurrences(of: "(\\*\\*|__)(.+?)\\1", with: "$2", options: .regularExpression)
        s = s.replacingOccurrences(of: "(?<![\\w*])[*_](\\S[^*_]*?)[*_](?![\\w*])", with: "$1", options: .regularExpression)
        s = s.replacingOccurrences(of: "(?m)^\\s*([-*+]|\\d+[.)])\\s+", with: "", options: .regularExpression)
        s = s.replacingOccurrences(of: "(?m)^\\s*>\\s?", with: "", options: .regularExpression)
        s = s.replacingOccurrences(of: "\\|", with: " ", options: .regularExpression)
        s = s.replacingOccurrences(of: "[ \\t]{2,}", with: " ", options: .regularExpression)
        return s.trimmingCharacters(in: .whitespacesAndNewlines)
    }
}
