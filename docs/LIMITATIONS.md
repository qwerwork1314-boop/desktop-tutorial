# Omni vs. Siri — what iOS allows

Omni is built only on documented, public iOS APIs and runs on a normal,
non-jailbroken iPhone. That makes some Siri behaviours impossible. This page
lists each difference and the closest legitimate alternative Omni implements.

| Siri can… | Omni cannot, because… | What Omni does instead |
|---|---|---|
| Listen for “Hey Siri” at any time | Third-party apps may not record audio in the background or run a wake-word detector while they are not active. | Start from the **Action Button**, a **Control Center / Lock Screen control**, **Back Tap**, Siri (“Start Omni”), Spotlight or the app. |
| Open on side-button press-and-hold | Only apps with Apple's `com.apple.developer.side-button-access.allow` entitlement, in regions where Apple offers it (currently Japan), can be chosen for the side button. | Optional **SideButton** build configuration with the `.assistant.activate` App Intent schema. The standard build does not need it and does not request it. |
| Show its own full-screen overlay above any app | Apps cannot draw over other apps or replace the Siri UI. | A dedicated minimal **voice scene** in Omni plus a **Live Activity** in the Dynamic Island and on the Lock Screen. |
| Expand the Dynamic Island whenever it wants | The system decides when an island expands (long-press, alerts). | Compact, minimal, expanded and Lock Screen presentations are all implemented; the compact view shows state, the expanded view (long-press) shows details and Stop. |
| Start listening without showing anything | iOS requires an app to be in the foreground to *start* microphone capture. | “Start Omni” uses `IntentModes.foreground(.immediate)`, so iOS brings Omni forward and listening starts immediately (haptic + Live Activity). |
| Keep listening indefinitely | — (Omni's own policy) | The mic runs only during a visible session (orange indicator), stops after an idle timeout (default 20 s) and a maximum session length (default 15 min). No silent-audio keep-alive is used. |
| Toggle Wi-Fi, Bluetooth, Focus, Low Power Mode, VPN, volume directly | No public API exists for third-party apps. | **Shortcut tools**: register a Shortcut that uses Apple's own actions (templates included). Omni runs it through `shortcuts://x-callback-url` and validates the result. |
| Set system volume | No public API (the `MPVolumeView` slider trick is undocumented UI manipulation and is not used). | Shortcut tool template “Volume”. |
| Read and change Clock app alarms | Third-party apps cannot access Clock alarms. | **AlarmKit** alarms and timers created by Omni (they ring in Silent mode, show a countdown in the Dynamic Island). |
| Send a message without showing anything | Third-party apps cannot send SMS/iMessage/email silently. | The system compose sheet opens pre-filled; Omni reports “sent” only if iOS reports `.sent`. |
| Place a call without a prompt | iOS shows its own confirmation for `tel:` links from apps. | Omni asks first (sensitive action), then hands off to the Phone app. |
| Control HomeKit from the background | HomeKit control requires the app to be in the foreground. | Home tools run in the voice session (foreground). Locks, doors, garage doors and security systems always need approval. |
| Play anything from the Apple Music catalog | Catalog search requires a MusicKit developer token Omni does not ship. | Library playback via `MPMusicPlayerController.systemMusicPlayer`; otherwise Omni opens an Apple Music search. |
| Read your screen | Apps cannot capture other apps' screens. | “Analyze Image with Omni” App Intent: use it after Shortcuts' **Take Screenshot** action (assign to the Action Button or Back Tap). |
| Run in CarPlay / on Apple Watch | Not implemented. | — |

## Background vs. foreground actions

“Ask Omni” (Path A) runs in the background. In that mode only tools marked
`anywhere` are offered to the model (timers, alarms, reminders, calendar,
contacts lookup, music control, device status, clipboard). Tools that need the
UI — calls, messages, mail, opening apps or web pages, HomeKit, brightness,
Shortcut tools — are withheld, and the model is told to suggest the voice
session instead. This is enforced in `ToolRegistry.specs(isForeground:)` and
again in `ToolCallExecutor` (foreground-only tools return an error if called
in the background).

## Entitlements and signing

| Capability | Entitlement | Free Apple ID (Sideloadly / SideStore) | Paid developer account |
|---|---|---|---|
| App Intents, App Shortcuts, Action Button, controls | none | ✅ | ✅ |
| Live Activities / Dynamic Island | none (Info.plist `NSSupportsLiveActivities`) | ✅ | ✅ |
| AlarmKit | none (usage description) | ✅ | ✅ |
| Speech, microphone, EventKit, Contacts, MediaPlayer | none (usage descriptions) | ✅ | ✅ |
| HomeKit | `com.apple.developer.homekit` | ⚠️ Usually kept by sideloading tools, but this depends on the tool and the account. Requires physical device verification. | ✅ |
| Side Button assistant | `com.apple.developer.side-button-access.allow` | ❌ Not available. Apple grants it per app. | Only if Apple grants it to your App ID, in supported regions. |

Omni does not claim that free provisioning supports any capability that needs
additional Apple authorization. If a sideloading tool strips the HomeKit
entitlement, the Home tools report that access is unavailable; everything else
keeps working.
