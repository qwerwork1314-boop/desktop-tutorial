# Omni: an AI voice assistant for iPhone, started from the Action Button

Omni is a native iOS 26 app (Swift, SwiftUI) that gets as close to a Siri
replacement as a normal, non-jailbroken iPhone allows. Press the **Action
Button** and Omni starts listening right away. A **Live Activity** in the
Dynamic Island shows what it is doing. You talk to the AI model **you** chose,
it carries out allowed actions on the phone, says the result, and ends the
session.

Omni only uses documented public Apple APIs: no jailbreak, private
frameworks, accessibility tricks or background microphone access.
[What iOS does not allow, and what Omni does instead →](docs/LIMITATIONS.md)

## Features

**Activation**
- `Start Omni` App Intent with `foreground(.immediate)` mode, assignable to the
  Action Button (as a Control or App Shortcut), Control Center, the Lock
  Screen, Back Tap, Spotlight and Siri phrases. Press again to stop.
- `Ask Omni` and `Analyze Image with Omni` run in the background from
  Shortcuts or Siri, with progress in the Dynamic Island and the answer
  returned to Shortcuts.
- Optional **SideButton** build for Apple's side-button assistant schema
  (`.assistant.activate`). It needs a restricted entitlement Apple grants per
  app (Japan only), so it is **not** part of the standard build.

**Dynamic Island and Lock Screen**
- Compact, minimal, expanded and Lock Screen layouts: model name, mic state,
  phase (listening, thinking, working, needs approval, speaking, done), tool
  name, plan step, short transcript or summary, Stop and Open buttons.
- Low-frequency updates in the island. The audio-reactive multicolour
  waveform runs in the app's own voice screen.
- AlarmKit timers show their own countdown activity.

**Voice**
- **Universal mode**: Apple speech recognition (on-device when available) →
  any text model with tools → streamed sentence-by-sentence speech. Includes
  echo cancellation, end-of-turn detection, barge-in, Bluetooth/AirPods, and
  recovery from interruptions and route changes.
- **Realtime mode**: speech-to-speech over an OpenAI Realtime-compatible
  WebSocket, with server VAD, interruption truncation and tool calls.
- English (US) and Traditional Chinese (Taiwan, Hong Kong); typed chat with
  images as a fallback.

**Models: bring your own key**
- OpenAI, Anthropic, Google Gemini, xAI, DeepSeek, OpenRouter, Ollama and any
  OpenAI-compatible endpoint. Each provider has a base URL, model ID (discovered
  from the provider, never hard-coded), custom headers, reasoning effort, max
  tokens, streaming, timeout and spending limits.
- Separate models for text, voice, realtime voice, background Shortcut
  requests and speech. API keys are stored in the Keychain.

**Actions**
- Timers and alarms (AlarmKit), reminders and calendar events (EventKit),
  contacts lookup, phone calls, Messages and Mail compose sheets, music
  playback and control, optional HomeKit accessories and scenes, opening apps and web
  pages, web search, clipboard, screen brightness, device status.
- **Shortcut tools**: register your own Shortcuts (Wi-Fi, Bluetooth, Focus, Low
  Power Mode, VPN, volume, anything) with a schema, risk level, confirmation
  rule and result check. [Guide →](docs/SHORTCUTS.md)
- Safety enforced in code: tool allowlist, JSON Schema validation, approval for
  sensitive, destructive or financial actions, prompt-injection containment for
  untrusted content, URL scheme policy, loop and budget limits, timeouts that
  report “unknown” instead of success, and global cancel.

**Settings**: providers, model roles, voice, Dynamic Island theme, device
actions, Shortcut tools, app launchers, permissions, privacy and retention,
API usage, measured performance. English and Traditional Chinese UI.

## Status

| | |
|---|---|
| OmniKit core (providers, agent loop, safety, Shortcuts bridge, voice helpers) | Automated tests pass on Linux and macOS in CI |
| iOS app + widget extension | Built in CI (Xcode 26.6, iOS 26.5 SDK) for simulator and device, packaged as a sideloadable IPA; see the latest **iOS CI** run |
| Behaviour on a physical iPhone | **Not yet verified.** See the [device test matrix](docs/DEVICE_TESTS.md) |

No latency figures are published until they have been measured on a device.
Omni measures them itself (Settings › Performance).

## Install

You need an iPhone with iOS 26. The **Preview Omni** shortcut tests the Action
Button and Dynamic Island without an API key. Voice and chat require a model
provider. The standard IPA does not include HomeKit; it has a separate build.

- **On Windows:** download the `Omni-ipa` artifact from GitHub Actions and
  install it with Sideloadly or SideStore using a free Apple ID (re-sign every 7
  days).
- **On a Mac:** `brew install xcodegen && xcodegen generate`, open
  `Omni.xcodeproj`, choose your team and run.

Step-by-step instructions, the capabilities each signing method supports, and
troubleshooting: **[docs/INSTALL.md](docs/INSTALL.md)**.

## Documentation

| Document | Contents |
|---|---|
| [docs/INSTALL.md](docs/INSTALL.md) | CI artifacts, Sideloadly, SideStore, Xcode signing, Side Button build, first-run setup |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Activation paths, Live Activity, agent and tool safety, providers, voice pipeline, privacy |
| [docs/SHORTCUTS.md](docs/SHORTCUTS.md) | Shortcut tools: building, registering, templates, safety |
| [docs/LIMITATIONS.md](docs/LIMITATIONS.md) | Omni vs. Siri, background vs. foreground actions, entitlements |
| [docs/DEVICE_TESTS.md](docs/DEVICE_TESTS.md) | Physical device test matrix and how to record results |

## Repository layout

```
project.yml                XcodeGen spec (targets, configurations, settings)
Omni/                      App: intents, voice, tools, Live Activity control, UI, persistence
OmniWidgets/               Widget extension: Live Activity UI, AlarmKit activity, controls
Shared/                    Types and intents used by both targets; string catalog
Packages/OmniKit/          Platform-independent core + tests
Config/                    Entitlements (standard and restricted SideButton)
scripts/                   CI helpers (xcodebuild wrapper, IPA packaging)
.github/workflows/ios.yml  Linux tests + macOS build, IPA artifacts
```

## Privacy

Omni has no server, analytics or third-party SDKs. Requests go directly from
the iPhone to the AI providers you configure. The microphone is on only during
a visible session and turns off after inactivity. History is optional, stored
on the device, and deleted automatically after the retention period you set.
