"""Fail packaging if an artifact inherits the wrong capabilities."""
import plistlib
import sys

EXPECTED = {
    "Omni.ipa": {},
    "Omni-HomeKit.ipa": {"com.apple.developer.homekit": True},
    "Omni-SideButton-restricted.ipa": {
        "com.apple.developer.homekit": True,
        "com.apple.developer.side-button-access.allow": True,
    },
}

if __name__ == "__main__":
    artifact, app, widget = sys.argv[1:]
    for description, path, expected in (
        ("app", app, EXPECTED[artifact]),
        ("widget", widget, {}),
    ):
        with open(path, "rb") as stream:
            actual = plistlib.load(stream)
        if actual != expected:
            sys.exit(f"{artifact}: {description} entitlements {actual!r}; expected {expected!r}")
    print(f"{artifact}: app and widget entitlements match")
