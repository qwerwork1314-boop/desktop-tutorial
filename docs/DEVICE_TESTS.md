# Physical device test matrix

Status legend:

- **Passed** — verified on a physical iPhone, with date, device, iOS version and build.
- **Failed** — verified on a physical iPhone and did not work (link the issue).
- **Restricted by iOS** — the behaviour is not possible for third-party apps; see [LIMITATIONS.md](LIMITATIONS.md).
- **Requires physical device verification** — implemented and compiled, not yet run on hardware.

> **Current state (this build):** the app and widget extension compile for
> device and simulator in CI, and the platform-independent core (OmniKit)
> passes its automated test suite on macOS and Linux. Last checked on
> 2026-12-07 (iOS CI run 47919472047, commit `864ffb5`, Xcode 26.6, iOS 26.5 SDK):
> simulator Debug, iPhone Release and Side Button builds succeeded with no
> warnings in project sources. The packaged `Omni.ipa` contains
> `OmniWidgets.appex` (WidgetKit extension), `zh-Hant.lproj` and App Intents
> metadata, declares Live Activities and only the `audio` background mode, and
> its only entitlement is HomeKit.
>
> **No test below has been run on a physical iPhone yet.** Compiling and
> simulator builds are not counted as physical verification. Nothing in this
> table is marked Passed until someone runs it on hardware and records the result.

Record results by replacing the status and filling in the last column, for example:
`Passed — 2026-12-10, iPhone 17 Pro, iOS 26.2, build 1 (Sideloadly, free Apple ID)`.

| # | Scenario | Expected result | Status | Evidence |
|---|---|---|---|---|
| 1 | Action Button → “Start Omni” (control or App Shortcut) from the Home Screen | Haptic; Omni voice scene opens; listening within ~1 s; Live Activity appears | Requires physical device verification | |
| 2 | Action Button while another app is open | Omni comes to the foreground and listens; Live Activity appears | Requires physical device verification | |
| 3 | Action Button while the iPhone is locked | iOS asks to unlock (foreground intent), then Omni listens | Requires physical device verification | |
| 4 | Action Button pressed again during a session | Session stops; mic off; Live Activity shows Stopped and dismisses | Requires physical device verification | |
| 5 | “Ask Omni” from Shortcuts/Siri without opening the app (Path A) | Live Activity shows thinking/tool/done; answer returned to Shortcuts | Requires physical device verification | |
| 6 | Dynamic Island compact presentation | Orb + phase/waveform glyph; updates on phase change | Requires physical device verification | |
| 7 | Dynamic Island expanded (long-press) | Model name, mic badge, timer, phase, tool name / step, detail, Stop + Open | Requires physical device verification | |
| 8 | Dynamic Island minimal (two activities) | Orb shown | Requires physical device verification | |
| 9 | Lock Screen Live Activity | Phase, detail, Stop button works without unlocking | Requires physical device verification | |
| 10 | Stop from Dynamic Island / Lock Screen / Control Center | `StopOmniSessionIntent` runs in background; mic off; activity dismissed | Requires physical device verification | |
| 11 | Microphone permission first run | System prompt; on deny, Omni offers typing instead | Requires physical device verification | |
| 12 | Speech recognition permission first run | System prompt; on deny, text fallback | Requires physical device verification | |
| 13 | Universal voice: question → spoken answer (en-US) | Partial transcript, end-of-turn on silence, streamed TTS | Requires physical device verification | |
| 14 | Universal voice in Traditional Chinese (zh-TW) | Recognition in zh-TW; reply spoken with zh-TW voice | Requires physical device verification | |
| 15 | Barge-in: speak while Omni talks (speaker) | Playback stops within ~0.3 s; new turn starts | Requires physical device verification | |
| 16 | Barge-in with AirPods | Same as 15; route shown in header | Requires physical device verification | |
| 17 | Realtime voice (OpenAI Realtime-compatible) | Low-latency speech-to-speech; truncate on interruption | Requires physical device verification | |
| 18 | Phone call interrupts a session | Session pauses; resumes or ends per iOS `shouldResume` | Requires physical device verification | |
| 19 | AirPods connect/disconnect mid-session | Engine restarts; session continues | Requires physical device verification | |
| 20 | Idle timeout | Mic turns off after the configured silence; activity shows “Microphone off after inactivity” | Requires physical device verification | |
| 21 | Maximum session length | Session ends at the limit | Requires physical device verification | |
| 22 | App sent to background during a voice session | Session continues (audio background mode, orange indicator) until idle timeout | Requires physical device verification | |
| 23 | Provider switching (OpenAI, Anthropic, Gemini, xAI, DeepSeek, OpenRouter, Ollama, custom) | Test connection succeeds; conversation works with each | Requires physical device verification | |
| 24 | Model discovery | Model list loads for providers that expose one | Requires physical device verification | |
| 25 | Spending limit reached | Request blocked with a clear message | Requires physical device verification | |
| 26 | Timer via voice (“set a timer for 5 minutes”) | AlarmKit permission prompt once; countdown in Dynamic Island; rings | Requires physical device verification | |
| 27 | Alarm via voice | Alarm scheduled and listed | Requires physical device verification | |
| 28 | Reminder and calendar creation | Item created and verified by re-fetch | Requires physical device verification | |
| 29 | Delete calendar event | Destructive confirmation card; deleted only after approval | Requires physical device verification | |
| 30 | Call a contact | Contact lookup → confirmation → iOS call prompt | Requires physical device verification | |
| 31 | Compose message / email | System sheet pre-filled; “sent” reported only when iOS reports sent | Requires physical device verification | |
| 32 | Music play/pause/next and library playback | Player state verified after the action | Requires physical device verification | |
| 33 | HomeKit accessory on/off, scene | Value read back to verify; locks/doors need approval | Requires physical device verification | |
| 34 | Shortcut tool round trip (x-callback) | Shortcuts runs, returns to Omni, result validated | Requires physical device verification | |
| 35 | Shortcut tool returns an error / is cancelled | Failure reported, not success | Requires physical device verification | |
| 36 | Shortcut tool times out | “Result unknown” reported | Requires physical device verification | |
| 37 | Analyze Image with Omni after Take Screenshot | Vision model answers about the screenshot | Requires physical device verification | |
| 38 | Prompt injection in a calendar event title | Later sensitive actions require approval (untrusted context) | Requires physical device verification | |
| 39 | Global cancellation during a tool call | Model request and waits cancelled; mic off | Requires physical device verification | |
| 40 | Live Activity dismissal after completion | Final state visible for the configured seconds, then dismissed | Requires physical device verification | |
| 41 | Cold vs. warm activation latency | Values appear in Settings › Performance (measured on device) | Requires physical device verification | |
| 42 | Side button (SideButton build, entitled App ID, supported region) | Press-and-hold launches Omni | Restricted by iOS (needs Apple-granted entitlement; region-limited) | |
| 43 | Wake word while the app is closed | — | Restricted by iOS | |
| 44 | Force-expand the Dynamic Island | — | Restricted by iOS | |
| 45 | Toggle Wi-Fi/Bluetooth/Focus/Low Power/VPN without Shortcuts | — | Restricted by iOS (use Shortcut tool templates) | |

## Latency

Omni does not publish latency numbers it has not measured. Settings ›
Performance shows medians for cold and warm activations measured on the user's
own iPhone (process start → intent, intent → voice screen, audio session,
listening, first transcript, request, first token, first spoken audio, and
end-of-speech → first spoken word). Each milestone is also emitted as an
`os_signpost` (subsystem `Omni`, category `Activation`) for Instruments.


## Standard IPA: offline activation smoke test

- [ ] Install the freshly built standard `Omni.ipa` using a free Personal Team; open it once.
- [ ] Without configuring a model or granting microphone permission, bind **Preview Omni** to the Action Button and long-press it.
- [ ] Verify the Dynamic Island or Lock Screen shows Omni and no microphone recording indicator appears. On an awake phone the preview is scheduled to end in 20 seconds; confirm dismissal on the device.
- [ ] Stop the preview, start a real session with a configured provider, and confirm the old preview timer does not stop the new session.
- [ ] In the standard build, confirm no Home permissions row or HomeKit tools appear. Test the separate HomeKit configuration on a device with a matching profile.
