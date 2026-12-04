import os
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

# Never let a developer's real keys leak into tests.
for k in ("GEMINI_API_KEY", "MINIMAX_API_KEY"):
    os.environ.pop(k, None)
os.environ["MOCK_DELAY_SECONDS"] = "0.05"

from fastapi.testclient import TestClient  # noqa: E402

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402
import make_test_video  # noqa: E402

TEST_VIDEO_SECONDS = 60.0


@pytest.fixture(autouse=True)
def _no_keyring(monkeypatch):
    """Keep the OS credential store out of tests."""
    import app.secrets_store as ss

    class _NoKeyring:
        @staticmethod
        def get_password(*a, **k):
            return None

    monkeypatch.setitem(sys.modules, "keyring", _NoKeyring)
    yield ss


@pytest.fixture(scope="session")
def sample_video(tmp_path_factory) -> Path:
    d = tmp_path_factory.mktemp("video")
    out = d / "sample_vod.mp4"
    make_test_video.build(str(out), TEST_VIDEO_SECONDS)
    return out


@pytest.fixture(scope="session")
def short_video(tmp_path_factory) -> Path:
    d = tmp_path_factory.mktemp("short")
    out = d / "short_clip.mp4"
    make_test_video.build(str(out), 25.0)
    return out


@pytest.fixture
def settings(tmp_path) -> Settings:
    s = Settings()
    s.data_dir = tmp_path / "data"
    s.max_retries = 1
    s.mock_delay_seconds = 0.05
    s.ensure_dirs()
    return s


@pytest.fixture
def client(settings):
    app = create_app(settings)
    with TestClient(app) as c:
        c.app_ref = app
        yield c


def wait_done(client, pid, aid, timeout=30.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        a = client.get(f"/api/projects/{pid}/analyses/{aid}").json()
        if a["status"] not in ("queued", "running"):
            return a
        time.sleep(0.05)
    raise AssertionError("analysis did not finish")


@pytest.fixture
def prepared_project(client, sample_video, settings):
    settings.clip_max_height = 360   # faster; media tests cover full resolution
    r = client.post("/api/projects", json={"path": str(sample_video), "meta": {"map": "Ascent", "agent": "Jett",
                                                                              "side": "attack", "rank": "白金"}})
    assert r.status_code == 200, r.text
    pid = r.json()["id"]
    r = client.put(f"/api/projects/{pid}/segments", json={"segments": [{"start": 12, "end": 30}, {"start": 40, "end": 58}]})
    assert r.status_code == 200, r.text
    r = client.post(f"/api/projects/{pid}/prepare")
    assert r.status_code == 200, r.text
    return pid


def run_analysis(client, pid, provider="mock", mode="video", model=None, **extra):
    q = {"provider": provider, "mode": mode}
    if model:
        q["model"] = model
    plan = client.get(f"/api/projects/{pid}/plan", params=q).json()
    body = {"provider": provider, "mode": mode, "confirm": True, "plan_token": plan["token"], **extra}
    if model:
        body["model"] = model
    r = client.post(f"/api/projects/{pid}/analyses", json=body)
    assert r.status_code == 200, r.text
    return wait_done(client, pid, r.json()["id"])
