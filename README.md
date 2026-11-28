# LAN Transfer (區網傳輸)

An iPhone app (SwiftUI, iOS 16+) that turns your phone into a local web server. Open the
address it shows in any browser on a computer on the same Wi‑Fi, and drag files onto the page
to send them to the iPhone. You don't need a desktop app or a Mac.

- Runs on Apple's `Network.framework` (`NWListener`), with no third-party dependencies.
- Uploads are parsed as streaming `multipart/form-data` and written straight to disk with
  `FileHandle`, so multi-GB videos don't use up RAM.
- UTF‑8 filenames (e.g. Traditional Chinese) are kept. A duplicate name gets a counter:
  `photo (1).jpg`.
- Received files go to the app's Documents folder. You can also see them in the Files app
  (On My iPhone → LAN Transfer).
- In the app you can preview with QuickLook, share, save to Photos, and swipe to delete.
- The app and the web page are both in English and 繁體中文, and you can switch languages
  instantly.
- Auto-Lock is turned off while the server runs.

## Build in the cloud (no Mac needed)

1. Push this repository to GitHub.
2. Go to **Actions → Build unsigned IPA → Run workflow** (it also runs on every push).
3. When it finishes, download the **LanTransfer-ipa** artifact. GitHub delivers it as a
   `.zip`, so unzip it to get `LanTransfer.ipa`.
4. Sideload `LanTransfer.ipa` with SideStore. It signs the app with your own Apple ID.

## Project layout

| Path | Purpose |
| --- | --- |
| `project.yml` | XcodeGen spec (generates `LanTransfer.xcodeproj` in CI) |
| `Supporting/Info.plist` | App Info.plist (permissions, file sharing, launch screen) |
| `Resources/*.lproj/InfoPlist.strings` | Localized app name and permission prompts |
| `Sources/Server` | HTTP server, streaming multipart parser, embedded web page |
| `Sources/Services` | Server lifecycle, Wi‑Fi/IP monitor, file store, Photos saver |
| `Sources/Views` | SwiftUI screens |
| `.github/workflows/build-ipa.yml` | GitHub Actions build that produces the unsigned IPA |
