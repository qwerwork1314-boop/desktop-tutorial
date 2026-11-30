"""OpenAI Codex integration through the official Codex CLI (``codex exec``).

We use only documented, user-authenticated entry points: the operator logs in with
``codex login`` (ChatGPT sign-in or API key) and this module runs
``codex exec --json`` non-interactively.  The GTA MCP server is attached through
Codex's own MCP configuration (``-c mcp_servers.gtao.url=...``), so Codex calls the
macro-level tools itself during its turn.  No credentials are read or stored here.

Verification: the command line and JSONL event names follow the Codex CLI
documentation as of late 2025; they are UNVERIFIED against the operator's installed
version - use ``CodexSettings.extra_args`` if your CLI differs.
"""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
import tempfile
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from gtao_agent.config import CodexSettings
from gtao_agent.status import Verification

log = logging.getLogger(__name__)


@dataclass
class CodexRun:
    ok: bool
    final_message: str
    events: list[dict[str, Any]] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    error: str = ""
    exit_code: int | None = None
    duration_s: float = 0.0

    def parsed(self) -> Any:
        return json.loads(self.final_message)


class CodexRunner(Protocol):
    def run(self, prompt: str, output_schema: dict[str, Any] | None = None) -> CodexRun: ...


def parse_jsonl_events(lines: Sequence[str]) -> CodexRun:
    """Fold ``codex exec --json`` output into a CodexRun (robust to unknown events)."""
    events: list[dict[str, Any]] = []
    final = ""
    usage: dict[str, int] = {}
    tools: list[dict[str, Any]] = []
    error = ""
    for line in lines:
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        events.append(ev)
        et = ev.get("type", "")
        item = ev.get("item") or {}
        if et == "item.completed" and item.get("type") in ("agent_message", "assistant_message"):
            final = str(item.get("text", final))
        elif et == "item.completed" and item.get("type") == "mcp_tool_call":
            tools.append({k: item.get(k) for k in ("server", "tool", "status", "arguments")})
        elif et == "turn.completed":
            usage = {k: int(v) for k, v in (ev.get("usage") or {}).items() if isinstance(v, int | float)}
        elif et in ("turn.failed", "error"):
            err = ev.get("error") or {}
            error = str(err.get("message") if isinstance(err, dict) else err) or str(
                ev.get("message", "error")
            )
    return CodexRun(
        ok=not error and bool(final),
        final_message=final,
        events=events,
        usage=usage,
        tool_calls=tools,
        error=error,
    )


class CodexCli:
    verification = Verification.UNVERIFIED

    def __init__(self, settings: CodexSettings, now: Callable[[], float]) -> None:
        self.s = settings
        self._now = now
        self._lock = threading.Lock()  # one Codex turn at a time
        self._last_start = -1e9

    def available(self) -> bool:
        return shutil.which(self.s.binary) is not None

    def build_command(self, schema_path: Path | None, out_path: Path, attach_mcp: bool = True) -> list[str]:
        cmd = [
            self.s.binary,
            "exec",
            "--json",
            "--skip-git-repo-check",
            "--sandbox",
            self.s.sandbox,
            "--output-last-message",
            str(out_path),
        ]
        if self.s.model:
            cmd += ["--model", self.s.model]
        if schema_path is not None:
            cmd += ["--output-schema", str(schema_path)]
        if attach_mcp:
            cmd += ["-c", f'mcp_servers.gtao.url="{self.s.mcp_url}"']
        cmd += list(self.s.extra_args)
        cmd.append("-")  # prompt on stdin
        return cmd

    def run(self, prompt: str, output_schema: dict[str, Any] | None = None) -> CodexRun:
        with self._lock:
            wait = self.s.min_interval_s - (self._now() - self._last_start)
            if wait > 0:
                return CodexRun(False, "", error=f"rate limited by local policy; retry in {wait:.1f}s")
            if not self.available():
                return CodexRun(
                    False,
                    "",
                    error=f"Codex CLI '{self.s.binary}' not found; install it and run 'codex login'",
                )
            self._last_start = self._now()
            with tempfile.TemporaryDirectory(prefix="gtao_codex_") as td:
                tdp = Path(td)
                schema_path = None
                if output_schema is not None:
                    schema_path = tdp / "schema.json"
                    schema_path.write_text(json.dumps(output_schema), encoding="utf-8")
                out_path = tdp / "last.txt"
                cmd = self.build_command(schema_path, out_path)
                t0 = self._now()
                try:
                    proc = subprocess.run(
                        cmd,
                        input=prompt,
                        capture_output=True,
                        text=True,
                        timeout=self.s.timeout_s,
                        encoding="utf-8",
                    )
                except subprocess.TimeoutExpired:
                    return CodexRun(False, "", error=f"codex exec timed out after {self.s.timeout_s}s")
                run = parse_jsonl_events(proc.stdout.splitlines())
                run.exit_code = proc.returncode
                run.duration_s = self._now() - t0
                if out_path.exists():
                    run.final_message = out_path.read_text(encoding="utf-8").strip() or run.final_message
                if proc.returncode != 0 and not run.error:
                    run.error = (proc.stderr or "").strip()[-2000:] or f"exit code {proc.returncode}"
                run.ok = proc.returncode == 0 and not run.error and bool(run.final_message)
                return run
