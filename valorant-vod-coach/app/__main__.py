"""Entry point: `python -m app`. Always binds to loopback."""
from __future__ import annotations

import sys

import uvicorn

from .config import LOOPBACK_HOSTS, get_settings


def resolve_host(requested: str) -> str:
    if requested not in LOOPBACK_HOSTS:
        raise SystemExit(f"拒絕綁定 {requested}：本工具只允許 127.0.0.1（本機）")
    return "127.0.0.1" if requested == "localhost" else requested


def main() -> None:
    s = get_settings()
    host = resolve_host(s.host)
    print(f"VALORANT VOD Coach: http://{host}:{s.port}  （Ctrl+C 結束）")
    from .main import create_app

    uvicorn.run(create_app(s), host=host, port=s.port, log_level="info", access_log=False)


if __name__ == "__main__":
    sys.exit(main())
