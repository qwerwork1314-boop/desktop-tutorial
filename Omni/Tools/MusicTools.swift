import Foundation
import MediaPlayer
import OmniKit

/// Controls the system Music player. Playback control works without extra
/// permission; playing a specific song needs Media & Apple Music access and
/// covers the user's library (Apple Music catalog search needs a MusicKit
/// developer token, which Omni does not ship).
enum MusicAccess {
    static func ensureLibraryAccess() async throws {
        switch MPMediaLibrary.authorizationStatus() {
        case .authorized:
            return
        case .notDetermined:
            let status = await withCheckedContinuation { continuation in
                MPMediaLibrary.requestAuthorization { continuation.resume(returning: $0) }
            }
            guard status == .authorized else { throw ToolFailure("Music library access was not granted.") }
        default:
            throw ToolFailure("Omni has no access to the music library. The user can allow it in Settings › Apps › Omni.")
        }
    }

    @MainActor
    static func nowPlaying() -> JSONValue {
        let player = MPMusicPlayerController.systemMusicPlayer
        let state: String = switch player.playbackState {
        case .playing: "playing"
        case .paused: "paused"
        case .stopped: "stopped"
        case .interrupted: "interrupted"
        case .seekingForward, .seekingBackward: "seeking"
        @unknown default: "unknown"
        }
        var output: [String: JSONValue] = ["state": .string(state)]
        if let item = player.nowPlayingItem {
            output["title"] = .string(item.title ?? "")
            output["artist"] = .string(item.artist ?? "")
            output["album"] = .string(item.albumTitle ?? "")
        }
        return .object(output)
    }
}

struct MusicControlTool: AgentTool {
    let spec = ToolSpec(
        name: "control_music",
        description: "Controls the Music app player: play, pause, next, previous, or report what is playing.",
        inputSchema: Schema.object([
            "action": Schema.enumeration(["play", "pause", "next", "previous", "now_playing"], "Action"),
        ], required: ["action"])
    )
    let displayName = String(localized: "Music")
    let risk: ToolRisk = .safe

    func execute(arguments: JSONValue, context: ToolInvocationContext) async throws -> ToolOutcome {
        let action = arguments.string("action") ?? "now_playing"
        await MainActor.run {
            let player = MPMusicPlayerController.systemMusicPlayer
            switch action {
            case "play": player.play()
            case "pause": player.pause()
            case "next": player.skipToNextItem()
            case "previous": player.skipToPreviousItem()
            default: break
            }
        }
        if action != "now_playing" { try await Task.sleep(for: .milliseconds(600)) }
        let status = await MainActor.run { MusicAccess.nowPlaying() }
        let state = status["state"]?.stringValue
        let verified: Bool = switch action {
        case "play", "next", "previous": state == "playing"
        case "pause": state != "playing"
        default: true
        }
        return ToolOutcome(status: verified ? .success : .failure, output: status,
                           summary: verified ? "Music: \(action)" : "The player did not respond (is something queued in Music?)",
                           verified: verified)
    }
}

struct PlayMusicTool: AgentTool {
    let spec = ToolSpec(
        name: "play_music",
        description: "Plays songs from the user's music library matching a song title, artist, album or playlist. If nothing matches, it opens an Apple Music search instead.",
        inputSchema: Schema.object([
            "query": Schema.string("Song, artist, album or playlist name", maxLength: 200),
            "kind": Schema.enumeration(["song", "artist", "album", "playlist"], "What the query names"),
            "shuffle": Schema.boolean("Shuffle"),
        ], required: ["query"])
    )
    let displayName = String(localized: "Play music")
    let risk: ToolRisk = .safe

    func execute(arguments: JSONValue, context: ToolInvocationContext) async throws -> ToolOutcome {
        guard let query = arguments.string("query") else { throw ToolFailure("Missing query.") }
        try await MusicAccess.ensureLibraryAccess()
        let kind = arguments.string("kind") ?? "song"
        let items: [MPMediaItem] = {
            let mediaQuery: MPMediaQuery
            let property: String
            switch kind {
            case "artist": mediaQuery = .artists(); property = MPMediaItemPropertyArtist
            case "album": mediaQuery = .albums(); property = MPMediaItemPropertyAlbumTitle
            case "playlist": mediaQuery = .playlists(); property = MPMediaPlaylistPropertyName
            default: mediaQuery = .songs(); property = MPMediaItemPropertyTitle
            }
            mediaQuery.addFilterPredicate(MPMediaPropertyPredicate(value: query, forProperty: property, comparisonType: .contains))
            return mediaQuery.items ?? []
        }()

        if items.isEmpty {
            guard context.isForeground else { return .failure("“\(query)” is not in the music library.") }
            var components = URLComponents(string: "https://music.apple.com/search")!
            components.queryItems = [URLQueryItem(name: "term", value: query)]
            guard let url = components.url else { return .failure("Nothing matched “\(query)”.") }
            let opened = await URLOpener.open(url)
            return opened
                ? .handedOff("“\(query)” is not in the library; opened an Apple Music search so the user can pick it.")
                : .failure("Nothing in the library matched “\(query)”.")
        }

        let shuffle = arguments.bool("shuffle") ?? (kind != "song")
        let collection = MPMediaItemCollection(items: Array(items.prefix(200)))
        await MainActor.run {
            let player = MPMusicPlayerController.systemMusicPlayer
            player.setQueue(with: collection)
            player.shuffleMode = shuffle ? .songs : .off
            player.play()
        }
        try await Task.sleep(for: .milliseconds(800))
        let status = await MainActor.run { MusicAccess.nowPlaying() }
        let playing = status["state"]?.stringValue == "playing"
        return ToolOutcome(status: playing ? .success : .failure, output: status,
                           summary: playing ? "Playing \(items.count) tracks for “\(query)”" : "Playback did not start",
                           verified: playing)
    }
}
