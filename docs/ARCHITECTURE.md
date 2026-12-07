# Omni architecture

```
┌──────────────── Activation ────────────────┐
│ Action Button · Control Center/Lock Screen │──StartOmniAssistantIntent (foreground .immediate)──┐
│ control · Back Tap · Siri/Spotlight phrase │                                                     │
│ Side button (SideButton build only)        │──OmniSideButtonIntent (.assistant.activate)───────┤
│ Shortcuts “Ask Omni” / “Analyze Image”     │──AskOmniIntent (background, LiveActivityIntent)──┐ │
└────────────────────────────────────────────┘                                                   │ │
                                                                                                 │ ▼
                       ┌─────────────── Omni app process ────────────────────────────────────────┴───┐
                       │ AssistantCoordinator ── LiveActivityController ── ActivityKit ─▶ Dynamic    │
                       │   │                                                            Island /   │
                       │   ├─ VoiceSessionController (Path B)                           Lock Screen │
                       │   │    AudioSessionController · AudioEngineIO (AEC, VAD levels)            │
                       │   │    Universal: SpeechRecognizerService → AgentEngine → SpeechOutput     │
                       │   │    Realtime:  RealtimeConnection (WebSocket) + ToolCallExecutor        │
                       │   ├─ TextSessionController (typed chat, images)                            │
                       │   └─ ShortcutRequestRunner (Path A, background)                            │
                       │                                                                            │
                       │ AssistantRuntime: providers · ToolRegistry · system prompt                │
                       │ Tools: alarms, calendar, reminders, contacts, calls, messages, mail,      │
                       │        music, HomeKit, web, apps, clipboard, brightness, Shortcut tools   │
                       │ SettingsStore (UserDefaults) · KeychainStore · SwiftData history/usage    │
                       └───────────────────────────────┬────────────────────────────────────────────┘
                                                       │ uses
                       ┌───────────────────────────────▼────────────────────────────────────────────┐
                       │ OmniKit (Swift package, no UIKit; tested on Linux and macOS)               │
                       │ Providers: OpenAI-compatible Chat Completions · Anthropic Messages ·       │
                       │            Gemini generateContent · SSE · model discovery                  │
                       │ AgentEngine + ToolCallExecutor · TaskPlan · JSONSchemaValidator            │
                       │ URLSafetyPolicy · ShortcutToolDefinition · XCallbackBridge/CallbackBroker  │
                       │ RealtimeProtocol · SentenceSegmenter · AudioMath (levels, VAD, PCM)        │
                       └────────────────────────────────────────────────────────────────────────────┘
```

## Targets

| Target | Contents |
|---|---|
| `Omni` (app) | `Omni/` + `Shared/`. Intents, voice, tools, UI, persistence. |
| `OmniWidgets` (app extension) | `OmniWidgets/` + `Shared/`. Live Activity UI (compact, minimal, expanded, Lock Screen), AlarmKit countdown activity, Start/Stop controls. Built with `WIDGET_EXTENSION`. |
| `OmniKit` (Swift package) | Everything that does not need iOS frameworks. Swift 6 language mode. |

`Shared/` holds the types both processes need: `OmniActivityAttributes`, the
`AssistantPhase` enum, themes and glyphs, `StartOmniAssistantIntent`,
`StopOmniSessionIntent` and `OpenOmniIntent` (the widget's buttons and controls
run them). Build configurations: **Debug**, **Release**, and **SideButton**
(Release + restricted entitlement + `OMNI_SIDE_BUTTON`). The project is
generated from `project.yml` by XcodeGen.

## Activation paths

**Path B: voice session (Action Button).** `StartOmniAssistantIntent` declares
`supportedModes = .foreground(.immediate)`. iOS brings Omni forward before
`perform()` runs, so the microphone can start legitimately. The coordinator
gives a haptic, starts the Live Activity and opens the minimal voice scene
(`VoiceSessionView`), and `VoiceSessionController` starts listening. Pressing
the button again during a session stops it. The session ends on a stop phrase,
on Stop (in the app, Dynamic Island, Lock Screen, Control Center), after the
idle timeout, or at the maximum length. The `audio` background mode lets an
active conversation continue if you switch apps, with the orange microphone
indicator showing. Omni never plays silent audio and never starts the
microphone from the background.

**Path A: “Ask Omni” (no app UI).** `AskOmniIntent` is a background
`LiveActivityIntent`. `ShortcutRequestRunner` starts a Live Activity, runs the
agent with the *Shortcut agent* model and only tools that work without UI, asks
for confirmation through `requestConfirmation(dialog:)`, and returns the answer
to Shortcuts/Siri, which shows or speaks it. `AnalyzeImageWithOmniIntent` does
the same with an image (resized to at most 1568 px and JPEG-encoded).

## Live Activity / Dynamic Island

`LiveActivityController` (app) owns one `Activity<OmniActivityAttributes>`:

- **Attributes:** session ID, model name, start time, theme, display options.
- **ContentState:** phase (starting, listening, thinking, working,
  needs approval, speaking, done, failed, stopped), short detail text, tool
  name, mic state, a few coarse level samples, plan step x of y.
- Phase changes are sent immediately; transcript/detail changes are throttled
  to at most one update per second. The waveform in the island is drawn from
  the phase and a handful of coarse samples, not streamed audio. The audio-
  reactive waveform (`AuroraWaveformView`, Canvas + TimelineView, driven by
  real input and output levels) runs only in the app's own UI.
- On completion the final state stays for the configured linger time
  (`dismissalPolicy: .after`), then the activity is dismissed. Stop ends it
  immediately.
- The Stop button is a `Button(intent: StopOmniSessionIntent())`, which runs in
  the app process in the background.

The system decides when the island expands. Omni does not try to force it.

## Agent loop and tool safety

`AgentEngine` (OmniKit) runs **model → tool calls → results → model** until
the model answers or a limit is hit. `ToolCallExecutor` is the single place
that executes a tool call, used both by the engine and by realtime voice
sessions (whose function calls arrive over the WebSocket). It enforces:

| Rule | Where |
|---|---|
| Only registered, enabled tools run (allowlist). Unknown names are returned to the model as errors. | `ToolRegistry`, `ToolCallExecutor` |
| Arguments must validate against the tool's JSON Schema. | `JSONSchemaValidator` |
| Background runs only offer and run `anywhere` tools. | `ToolRegistry.specs(isForeground:)`, executor |
| Confirmation for `sensitive`, `destructive`, `financial` (and `privacy` when Settings › Privacy asks for it). Destructive and financial actions always ask. | `ConfirmationPolicy`, executor + `ConfirmationCenter` UI / spoken yes-no / `requestConfirmation` |
| After untrusted content (Shortcut output, calendar event and reminder text) enters the context, every non-safe action asks first. Untrusted output is wrapped as `untrusted_external_content` with a notice. | `ToolResultFormatter`, `contextIsTainted` |
| Per turn: ≤ 8 model rounds, ≤ 12 tool calls, each identical call ≤ 2 times; tool timeout 45 s by default; Shortcut tools use their own timeout and compose sheets wait up to 10 min for the user. A timeout returns at once even if the action ignores cancellation. | `AgentConfiguration` |
| Tool output is truncated (6000 characters) and sanitised. | executor |
| Results carry `status` and `verified`. The system prompt tells the model to report success only for verified results, and timeouts say “effect unknown”. | `ToolOutcome`, system prompt |
| URLs: web pages only `http(s)`; apps only allowlisted schemes; `tel:`, `sms:`, `mailto:`, `shortcuts:`, `javascript:`, `file:`, settings URLs, etc. are never opened by generic tools. | `URLSafetyPolicy` |
| Spending limits per provider profile (monthly budget in USD from your token prices, maximum requests per day) are checked before each model request. | `ProfileUsageGuard` + `PersistenceController` |
| Global cancellation: Stop cancels the model stream, tool waits, confirmations and Shortcut callbacks. | `AssistantCoordinator.stopEverything` |

Multi-step tasks use the built-in `update_plan` tool, shown in the UI and as
step x of y in the Live Activity.

Tools verify their effect where iOS allows it: reminders and events are fetched
again after saving, HomeKit characteristics are read back, the music player
state is checked, and AlarmKit returns the scheduled alarm. Calls and compose
sheets are handed to iOS. Omni reports “sent” only if the compose sheet
reports `.sent`, and a call as “handed off to the Phone app”.

## Providers

`ProviderProfile` stores the provider kind, base URL, model ID, custom headers
(secret values in the Keychain), reasoning effort, max output tokens,
temperature, streaming, timeout, vision/tool support, an optional speech voice,
realtime protocol version and spending limits. Three wire protocols cover all
providers:

- **OpenAI Chat Completions**: OpenAI, xAI, DeepSeek, OpenRouter, Ollama
  (`/v1`), custom OpenAI-compatible.
- **Anthropic Messages**: native tool use; reasoning effort maps to an extended-thinking budget.
- **Gemini generateContent**: function declarations; reasoning effort maps to `thinkingConfig`.

All three stream over SSE and normalise text, reasoning, tool calls and usage
into `LLMStreamEvent`. Model discovery uses each provider's list-models
endpoint. Omni ships **no model IDs**: you choose from the discovered list or
type one. Roles (text, voice, realtime, Shortcut agent, speech) each point to a
profile.

## Voice pipeline

**Universal mode** (works with any text model):

1. `AudioSessionController`: `.playAndRecord` with speaker, Bluetooth HFP/A2DP
   and ducking options; handles interruptions, route changes and media-services
   resets.
2. `AudioEngineIO`: one `AVAudioEngine` with **voice processing** (echo
   cancellation) on the input node. A tap feeds the recogniser and the level
   meter. A player node plays TTS. Played frames are counted per buffer for
   accurate barge-in truncation.
3. `SpeechRecognizerService`: `SFSpeechAudioBufferRecognitionRequest`, on-device
   when available, punctuation, en-US / zh-TW / zh-HK.
4. End of turn: energy-based VAD over the adaptive noise floor (`AudioMath`) +
   configurable silence (default 900 ms).
5. `AgentEngine` streams the answer. `SentenceSegmenter` splits it into
   sentences, and `SpeechOutput` speaks each one as it completes
   (`AVSpeechSynthesizer.write` into the engine, so echo cancellation sees it; an
   optional OpenAI-compatible `/audio/speech` voice falls back to the system
   voice on error). Chinese text uses a zh-TW voice.
6. **Barge-in**: speech above max(noise floor + 20 dB, −38 dB) for ≥ 280 ms
   while Omni talks stops playback and starts a new turn.
7. Confirmations during voice: the card is shown and Omni asks aloud. A spoken
   yes/no (English or Chinese) or a tap resolves it. Two unclear answers, silence
   or Stop count as “no”.

**Realtime mode** (OpenAI Realtime-compatible WebSocket): PCM16 24 kHz in both
directions, server VAD, `session.update` with the same tool specs and system
prompt, `conversation.item.truncate` on interruption using the frames actually
played, function calls executed by `ToolCallExecutor`, and `response.create`
after tool results. While a confirmation is pending, the model's response is
cancelled.

## Persistence and privacy

- **Settings**: JSON in `UserDefaults` (no secrets).
- **Secrets**: API keys and custom header values in the Keychain
  (`kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly`: not synced to iCloud and
  never restored onto another device).
- **History** (optional, on by default, retention 30 days): SwiftData
  conversations, messages, tool log, token usage. Tool arguments are not logged
  unless you turn that on. Delete everything in Settings › Privacy.
- Data leaves the phone only to the AI providers you configure. Speech
  recognition is on-device when supported. Otherwise Apple's speech service is
  used, as iOS describes in the permission prompt.
- No analytics, no third-party SDKs.

## Measuring performance

`PerformanceMonitor` records milestones per activation (process start, intent,
voice UI, audio session, listening, first partial transcript, request sent,
first token, first audio, end of speech) as `os_signpost` intervals and keeps
medians for cold and warm starts in Settings › Performance. No latency numbers
are published until they are measured on a device (see
[DEVICE_TESTS.md](DEVICE_TESTS.md)).

## Testing

- `swift test --package-path Packages/OmniKit`: provider encoding/decoding and
  SSE parsing per protocol, agent loop (allowlist, schema errors,
  confirmations, taint, loop caps, timeouts, cancellation), URL policy, Shortcut
  definitions and x-callback parsing, realtime protocol, sentence segmentation
  and audio maths.
- CI compiles the app and widget for the simulator and device (Release and
  SideButton) with Xcode 26.
- Hardware behaviour is tracked in [DEVICE_TESTS.md](DEVICE_TESTS.md).
