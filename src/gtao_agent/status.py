"""Verification status markers.

Every adapter/skill declares how far it has been validated.  The MCP server and the
dashboard surface this so nobody mistakes a stub for a working capability.
"""

from __future__ import annotations

from enum import StrEnum


class Verification(StrEnum):
    #: Covered by automated tests against *synthetic* frames rendered by gtao_agent.sim.
    #: Not yet validated on real game captures.
    SYNTHETIC_VERIFIED = "SYNTHETIC_VERIFIED"
    #: Validated against real recorded captures (fixture set with ground truth).
    CAPTURE_VERIFIED = "CAPTURE_VERIFIED"
    #: Code exists and is exercised by tests on its logic, but its assumptions about the
    #: real game (menu labels, layout, timings) have not been validated.
    UNVERIFIED = "UNVERIFIED"
    #: Interface only; calling it returns a structured "not implemented" result.
    STUB = "STUB"
