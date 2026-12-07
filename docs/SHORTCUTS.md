# Shortcut tools: let Omni use Apple's own Shortcuts actions

iOS has no public API for third-party apps to toggle Wi-Fi, Bluetooth, Focus,
Low Power Mode, VPN or system volume. The Shortcuts app has actions for all of
these. Omni's **Shortcut tools** let the model run Shortcuts **that you have
registered**, with a schema, a risk level, a confirmation rule and a result
check for each one.

Omni never runs a Shortcut you have not registered, and the model cannot choose
the Shortcut name, URL or callback.

## How a call works

```
model ──tool call {"on": true}──▶ ToolCallExecutor
   │  allowlist: is "set_wifi" a registered, enabled Shortcut tool?
   │  JSON Schema validation of the arguments
   │  foreground check (Shortcut tools only run in a voice/text session)
   │  confirmation card if the risk or policy requires it
   ▼
shortcuts://x-callback-url/run-shortcut?name=Omni%20Wi-Fi&input=text&text={"on":true}
    &x-success=omni://x-callback/success/<token>
    &x-error=omni://x-callback/error/<token>
    &x-cancel=omni://x-callback/cancel/<token>
   ▼
Shortcuts runs “Omni Wi-Fi” ─▶ returns to Omni with result=… (or errorMessage=…)
   ▼
CallbackBroker matches the one-time token ─▶ result validation ─▶ tool result to model
```

- The **token** is a random 128-bit one-time value. A result only counts if
  it carries the token of the call that is waiting for it, so another app
  cannot inject a result by opening an `omni://x-callback/...` link.
- A callback that arrives before Omni starts waiting is kept (at most 8, cleared
  when the session stops), so fast Shortcuts are not lost.
- If no callback arrives within the timeout (5–120 s, default 30 s), the tool
  reports **“result unknown”**, not success. The model is told not to claim the
  action happened.
- **Errors** (`x-error`) and **cancellation** (`x-cancel`) are reported as
  failures.
- The output is labelled **untrusted external content**. Once a Shortcut result
  enters the conversation, every later non-trivial action needs your approval,
  even if its policy is “never ask”. This stops a web page or file that the
  Shortcut read from instructing Omni to act.
- The same Shortcut with the same input can run at most twice per request, and
  every request has a cap on tool calls (12) and model rounds. A Shortcut
  cannot make Omni loop.

Shortcut tools are **foreground-only**: running a Shortcut through a URL
switches to the Shortcuts app and back. They are offered to the model in voice
and text sessions, not in the background “Ask Omni” action.

## Build the Shortcut

Every Omni Shortcut follows the same pattern:

1. **Receive input**: set the Shortcut to receive **Text** input (the
   *Receive … input* setting at the top of the editor). Omni passes the model's
   arguments as JSON text, which the Shortcut sees as *Shortcut Input*.
2. **Get Dictionary from Input** (*Get Dictionary from* → *Shortcut Input*).
3. **Get Dictionary Value** for each key you declared in the input schema.
4. Do the work with Apple's actions (*Set Wi-Fi*, *Set Focus*, *Set Volume*, …).
5. End with **Stop and Output** (or *Text* → *Stop and Output*). The output
   text comes back to Omni as the `result` and is checked by **Check result**.

If the Shortcut fails, use *Stop This Shortcut* (Shortcuts then reports an
error) or output a text your validation rejects.

Give the Shortcut the **exact name** you enter in Omni (case and spaces matter).

## Register it in Omni

Settings › Shortcut tools › **+** (or pick a template):

| Field | Meaning |
|---|---|
| Shortcut name | Exact name in the Shortcuts app. |
| Tool identifier | What the model calls, e.g. `set_wifi`: 3–48 characters, lowercase letters, digits and `_`, starting with a letter. It cannot reuse a built-in tool name or another Shortcut tool's name. |
| What it does | Description the model reads (10–1000 characters). Say when to use it and what the input means. |
| Input schema | JSON Schema with `"type": "object"`. Arguments are validated against it before the Shortcut runs (types, `required`, `enum`, `minimum`/`maximum`, `maxLength`, `additionalProperties: false`, …). |
| Risk | `safe`, `privacy` (reads personal data), `sensitive` (acts for you / contacts people), `destructive` (deletes or overwrites), `financial` (money). |
| Ask before running | `automatic` (ask for sensitive and above), `always`, `never`. **Destructive and financial tools always ask**, whatever you choose. |
| Permissions it uses | Free text shown on the confirmation card, e.g. “Changes network settings”. |
| Timeout | 5–120 s. |
| Check result | `none` (returning via x-success is enough), `non-empty`, `contains`, `regex`, or `JSON schema`. |

Use **Run test** in the editor with sample JSON input to check the round trip
before you enable the tool. Invalid definitions are not offered to the model.

## Templates

Settings › Shortcut tools › Templates pre-fills these definitions. You still
have to build the Shortcut itself in the Shortcuts app with the recipe shown.

| Template | Tool | Shortcut name | Input | Risk |
|---|---|---|---|---|
| Wi-Fi on/off | `set_wifi` | Omni Wi-Fi | `{"on": true}` | sensitive |
| Bluetooth on/off | `set_bluetooth` | Omni Bluetooth | `{"on": true}` | sensitive |
| Focus | `set_focus` | Omni Focus | `{"focus": "Work", "on": true}` | safe |
| Low Power Mode | `set_low_power_mode` | Omni Low Power | `{"on": true}` | safe |
| Volume | `set_volume` | Omni Volume | `{"percent": 40}` | safe |
| VPN connect/disconnect | `set_vpn` | Omni VPN | `{"connect": true}` | sensitive |
| Describe my screen | `describe_screen_shortcut` | Omni Screen Text | none | privacy |

Example recipe (**Omni Wi-Fi**):

1. *Get Dictionary from* **Shortcut Input**
2. *Get Dictionary Value* for **on** in **Dictionary**
3. *If* **Dictionary Value** *is* **true** → *Set Wi-Fi* **On**, *Otherwise* → *Set Wi-Fi* **Off**
4. *Text* `done`
5. *Stop and Output* **Text**

## Images of the screen

Apps cannot capture other apps' screens. To ask Omni about what is on screen,
make a Shortcut with **Take Screenshot** → **Analyze Image with Omni** (an Omni
action in Shortcuts, with an optional question) and assign it to the Action
Button or Back Tap. The image goes to the model you selected for text and the
answer is shown or spoken by Shortcuts. The “Describe my screen” template
instead extracts text with *Extract Text from Image* and returns only text.

## Running Omni *from* Shortcuts

Omni also provides actions you can use inside your own Shortcuts:

| Action | Runs | Returns |
|---|---|---|
| **Start Omni** | Foreground: opens the voice session | nothing |
| **Ask Omni** (Request) | Background, with Live Activity progress | the answer as text |
| **Analyze Image with Omni** (Image, Question) | Background | the answer as text |
| **Stop Omni** | Background | nothing |
| **Open Omni** (Mode: Voice/Text) | Foreground | nothing |

In the background, Ask Omni offers the model only actions that work without
the UI (timers, alarms, reminders, calendar, contact lookup, music control,
device status, clipboard). See [LIMITATIONS.md](LIMITATIONS.md#background-vs-foreground-actions).
