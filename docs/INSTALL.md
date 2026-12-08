# Building and installing Omni

Omni targets **iOS 26 or later** on iPhone (it was designed around iPhone 17 Pro:
Action Button + Dynamic Island). The iOS app can only be compiled by Xcode on
macOS. If you develop on **Windows**, GitHub Actions builds it for you on a macOS
runner and gives you an `.ipa` to sideload.

- [1. Get an IPA from GitHub Actions (Windows-friendly)](#1-get-an-ipa-from-github-actions-windows-friendly)
- [2. Install with Sideloadly (Windows or Mac, free Apple ID)](#2-install-with-sideloadly-windows-or-mac-free-apple-id)
- [3. Install with SideStore (on-device refresh)](#3-install-with-sidestore-on-device-refresh)
- [4. Build and sign with Xcode (Mac, free or paid account)](#4-build-and-sign-with-xcode-mac-free-or-paid-account)
- [5. The restricted Side Button build](#5-the-restricted-side-button-build)
- [6. First-run setup on the iPhone](#6-first-run-setup-on-the-iphone)
- [7. Troubleshooting](#7-troubleshooting)

## What each signing method supports

| | Free Apple ID (Sideloadly, SideStore, Xcode Personal Team) | Paid Apple Developer Program |
|---|---|---|
| App expires after | **7 days** (re-sign or refresh to keep using it) | 1 year (development/ad hoc profile) |
| Apps signed at once | 3 per device | unlimited |
| App IDs | 10 new App IDs per 7 days | unlimited |
| App Intents, Action Button, Siri phrases, Controls | ✅ | ✅ |
| Live Activities / Dynamic Island | ✅ | ✅ |
| Microphone, speech, AlarmKit, Calendars, Reminders, Contacts, Music | ✅ | ✅ |
| HomeKit (`com.apple.developer.homekit`) | Not included in standard Omni.ipa. | Separate Omni-HomeKit IPA; requires a matching HomeKit-enabled profile. |
| Side Button assistant (`com.apple.developer.side-button-access.allow`) | ❌ Never. Apple grants it per app. | Only if Apple granted it to your App ID, and only in supported regions (Japan). |
| TestFlight / App Store | ❌ | ✅ (App Review decides) |

The standard build requests neither HomeKit nor Side Button access.
HomeKit tools and the Home permission row are compiled only in the separate
`HomeKit` and `SideButton` configurations.

The app and its widget extension do not share an App Group, so sideloading
tools do not need to register one.

---

## 1. Get an IPA from GitHub Actions (Windows-friendly)

Every push runs `.github/workflows/ios.yml`:

1. **OmniKit tests (Linux)**: the platform-independent core (providers,
   agent loop, safety policies, Shortcuts bridge, voice helpers) is tested with
   Swift 6.2.
2. **Build iOS app (Xcode 26)** on a GitHub-hosted `macos-26-intel` runner. If
   GitHub cannot assign one, the same build runs on `macos-26` (arm64) instead
   (`.github/workflows/ios-build.yml` holds the steps):
   - installs XcodeGen and generates `Omni.xcodeproj` from `project.yml`;
   - runs the OmniKit tests again on macOS;
   - builds the iOS Simulator (Debug) and three iPhone configurations:
     standard (Release), HomeKit, and restricted SideButton;
   - packages the device builds as `.ipa` files (checking that the widget
     extension and the Traditional Chinese resources are inside) and uploads them.

To download:

1. Open the repository on GitHub → **Actions** → **iOS CI** → the newest run
   for your branch that lists the **Omni-ipa** artifact (normally the newest
   run with a green check).
2. Under **Artifacts**, download **`Omni-ipa`**. It is a zip that contains
   `Omni.ipa` and `SHA256SUMS.txt`. Artifacts are kept for 30 days, and you
   must be signed in to GitHub to download them.
3. Unzip it. Optional: check the hash in PowerShell with
   `Get-FileHash .\Omni.ipa -Algorithm SHA256` and compare it with `SHA256SUMS.txt`.

To build on demand, use **Actions → iOS CI → Run workflow** (the workflow has a
`workflow_dispatch` trigger). Pushes that only change Markdown or `docs/` do
not start a build.

The IPA is **ad-hoc signed** (`codesign -s -`), with its entitlements embedded so
that re-signing tools can see which capabilities Omni needs. It cannot be
installed as it is: a sideloading tool must re-sign it with your Apple ID.

> **Fork it first.** GitHub only runs Actions for repositories you can push
> to. Fork the repository, enable Actions in the fork (Actions tab → “I
> understand my workflows…”), and push or use **Run workflow**.

## 2. Install with Sideloadly (Windows or Mac, free Apple ID)

Requirements on Windows: [Sideloadly](https://sideloadly.io), and **iTunes and
iCloud for Windows installed from Apple's website** (the non-Microsoft-Store
versions), so that the Apple USB drivers are present.

1. Connect the iPhone by USB, unlock it and tap **Trust This Computer**.
2. Open Sideloadly, drag `Omni.ipa` onto it, choose your iPhone and enter an
   Apple ID. Use a secondary Apple ID if you prefer: Sideloadly signs in to
   Apple to create a free development certificate.
3. Click **Start**. Answer the two-factor prompt if asked.
4. On the iPhone, the first time only:
   - **Settings › Privacy & Security › Developer Mode** → on → restart → confirm.
   - **Settings › General › VPN & Device Management** → your Apple ID → **Trust**.
5. Open Omni.

**Bundle identifier.** Omni ships with the bundle ID `com.omniassistant.app`
(widget: `com.omniassistant.app.widgets`). If Sideloadly reports that the App
ID is not available, open **Advanced options** and set a different bundle ID.
Sideloadly rewrites the widget extension to match. Your settings and history
are tied to the bundle ID, so keep using the same one.

**Keeping it running.** Free signatures expire after 7 days. Re-sign with
Sideloadly before then; reinstalling over the existing app keeps your data. API
keys are stored in the Keychain with `ThisDeviceOnly` protection. They survive
a re-sign with the same bundle ID and certificate, but you may have to enter
them again if the signing certificate changes.

## 3. Install with SideStore (on-device refresh)

[SideStore](https://sidestore.io) signs apps on the iPhone itself and can
refresh them over Wi-Fi without a computer. Its setup (pairing file, the
LocalDevVPN/WireGuard tunnel it relies on) changes between releases, so follow
its current documentation. Then:

1. Copy `Omni.ipa` to the iPhone (Files app, AirDrop from a Mac, or a cloud drive).
2. In SideStore → **My Apps** → **+** → choose `Omni.ipa`.
3. Turn on **Developer Mode** and **trust** the developer profile as in section 2.
4. Refresh Omni in SideStore within 7 days.

The same free-account limits apply (3 apps, 10 App IDs per week, 7-day expiry,
no HomeKit in the standard build, no Side Button).

## 4. Build and sign with Xcode (Mac, free or paid account)

```sh
brew install xcodegen
git clone <your fork> omni && cd omni
xcodegen generate         # creates Omni.xcodeproj from project.yml
open Omni.xcodeproj
```

The generated `Omni.xcodeproj` is not committed, because `project.yml` is the
source of truth. CI prints the project it generated, base64-encoded between the
`OMNI_XCODEPROJ_BEGIN`/`END` markers in the “Print generated project” step, if
you need it without XcodeGen.

1. Select the **Omni** target → **Signing & Capabilities** → choose your
   **Team** (a free “Personal Team” works). Do the same for **OmniWidgets**.
2. If the bundle ID is taken, change `OMNI_BUNDLE_ID` in `project.yml` (one
   place; the widget ID follows it) and run `xcodegen generate` again.
3. Choose your iPhone and press **Run** (scheme Omni, configuration **Debug**
   or **Release**). Do not select the **SideButton** configuration unless
   section 5 applies to you: it will fail to sign.

For HomeKit, use the separate **Omni-HomeKit-ipa** artifact or the **HomeKit**
configuration in Xcode. To sign this variant, use a re-signing tool
with your development or ad hoc provisioning profile. The profile's App ID must
include HomeKit if you want the Home tools. Signing material (`.p12`,
`.mobileprovision`, `.cer`) is listed in `.gitignore`. Never commit it, and
never paste it into a GitHub Actions log. If you automate signing in CI, store
it in encrypted repository secrets.

## 5. The restricted Side Button build

Apple lets an assistant app be chosen for **press and hold on the side button**
only with the managed entitlement `com.apple.developer.side-button-access.allow`.
According to Apple's documentation this is available on iPhone in **Japan** only
(iOS 26.2 or later, Apple Account region Japan, device in Japan), and Apple
issues it per App ID on request.

- Build configuration **SideButton** = Release + `OMNI_SIDE_BUTTON` compile flag +
  `Config/Omni-SideButton.entitlements`. It compiles `OmniSideButtonIntent`,
  an App Intent with the `.assistant.activate` schema, which starts a voice
  session exactly like the Action Button.
- CI builds it and uploads **`Omni-SideButton-restricted-ipa`** so you can see
  that it compiles. **It will not install with a free Apple ID** and will not
  work without an Apple-issued provisioning profile for that entitlement.
- The standard build (`Omni-ipa`) does not contain the intent or the
  entitlement and does not need it. Without it, use the Action Button.

## 6. First-run setup on the iPhone

**Test the hardware entry point before setting up a model.** Open Omni once
after install. In iOS **Settings › Action Button › Shortcut**, assign
**Preview Omni** (繁體中文：「預覽 Omni」) and press and hold the **left** Action Button.
Look for Omni in the Dynamic Island, then lock the screen during the 20-second
preview to check the Lock Screen. The preview does not use the microphone,
network, or API key. This only tests activation and the display, not voice.
If the preview cannot start, ensure Live Activities are enabled for Omni and
stop any existing Omni session, then retry. The OS decides whether the island
is compact or expanded. After testing, switch the Action Button back to
**Start Omni** to use voice.


1. **Add a model provider.** Settings › Models & providers › **+**. Choose OpenAI,
   Anthropic, Google Gemini, xAI, DeepSeek, OpenRouter, Ollama or a custom
   OpenAI-compatible endpoint. Paste the API key (stored in the Keychain),
   tap **Discover models** or type a model ID from your provider's model list,
   then **Test connection**. Omni ships no model IDs of its own.
2. **Assign roles** (Settings › Default models). Text chat, voice, realtime voice,
   Shortcut/background agent and speech (TTS) can each use a different provider.
3. **Action Button.** iPhone **Settings › Action Button** → swipe to
   **Controls** → **Start Omni** (or **Shortcut** → Omni → **Start Omni**). The
   in-app guide is in Settings › Action Button & controls.
4. Press the Action Button once. Allow **Microphone** and **Speech
   Recognition**. Omni asks for Calendars, Reminders, Contacts, Home, Music and
   Alarms only the first time a tool needs them.
5. Optional: add **Start Omni** / **Stop Omni** to Control Center or the Lock
   Screen, set **Back Tap** (Accessibility › Touch › Back Tap) to Start Omni,
   and register Shortcut tools ([SHORTCUTS.md](SHORTCUTS.md)).
6. Optional language: Settings › Voice › Language → **Chinese, Traditional
   (Taiwan)** (or Hong Kong) for Traditional Chinese. The app UI follows the iPhone language (English or
   Traditional Chinese).

## 7. Troubleshooting

| Problem | Fix |
|---|---|
| “Unable to install” / “Integrity could not be verified” | Enable Developer Mode, trust the profile, and make sure the signing certificate is less than 7 days old (free accounts). |
| Sideloadly: “App ID not available” or the App ID limit | Use a different bundle ID (section 2); wait for the weekly App ID limit to reset. |
| “Start Omni” missing in Action Button / Shortcuts | Open Omni once after installing so iOS registers its App Shortcuts; restart the iPhone if it still doesn't appear. |
| No Dynamic Island activity | Settings › Omni › Live Activities must be on; Omni › Settings › Dynamic Island shows a demo. |
| Home tools say access is unavailable | The HomeKit entitlement was stripped by the signing tool or the account. Sign with a paid account to use HomeKit. |
| Voice stops after ~20 s of silence | The idle timeout works as designed (Settings › Privacy › Mic off after silence). |
| A push started no CI run | GitHub occasionally drops a push event. Use **Actions → iOS CI → Run workflow** on your branch. |
| A build step prints only heartbeat lines | The xcodebuild wrapper prints progress every 2 minutes. A build that runs longer than 15 minutes is stopped (the busy compiler processes and the log tail are printed) and retried once. The full logs are in the `xcodebuild-logs` artifact. |
| CI job stays “Queued” | It is waiting for a GitHub-hosted macOS runner; this can take several minutes. If no Intel runner is assigned at all, the arm64 fallback job builds instead (the run then shows a red ✗ for the unassigned job, but the fallback's artifacts are complete). |
