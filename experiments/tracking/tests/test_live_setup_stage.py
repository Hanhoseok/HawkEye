"""세팅 화면의 확대 · 이동 · 짚기 (scripts/live_setup.html 의 판) — node 로 돌린다. node 가 없으면 건너뛴다."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest


def test_stage_zoom_pan_and_tap():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node 가 없다")
    script = Path(__file__).with_name("live_setup_stage.test.mjs")
    r = subprocess.run([node, str(script)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
