"""Store an API key in the OS credential store (Windows Credential Manager) instead of .env.

Usage:  .venv\\Scripts\\python.exe scripts\\set_key.py gemini
        .venv\\Scripts\\python.exe scripts\\set_key.py minimax
        .venv\\Scripts\\python.exe scripts\\set_key.py gemini --delete
The key is read with getpass (not echoed, not stored in shell history).
"""
from __future__ import annotations

import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.secrets_store import ENV_NAMES, KEYRING_SERVICE  # noqa: E402


def main() -> int:
    if len(sys.argv) < 2 or sys.argv[1] not in ENV_NAMES:
        print(__doc__)
        return 1
    import keyring

    name = ENV_NAMES[sys.argv[1]]
    if "--delete" in sys.argv:
        keyring.delete_password(KEYRING_SERVICE, name)
        print(f"已從系統憑證庫刪除 {name}")
        return 0
    value = getpass.getpass(f"貼上 {name}（不會顯示）：").strip()
    if not value:
        print("沒有輸入，取消")
        return 1
    keyring.set_password(KEYRING_SERVICE, name, value)
    print(f"已存到系統憑證庫（服務名稱 {KEYRING_SERVICE}，項目 {name}）。.env 裡同名變數若有值會優先使用。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
