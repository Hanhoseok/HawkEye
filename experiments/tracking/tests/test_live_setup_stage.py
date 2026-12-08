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


def test_floor_point_step_has_zoom_buttons():
    """2단계(바닥 점)의 두 화면에도 확대 · 축소 · 전체 보기 단추가 있고 그 화면의 판에 이어져 있다."""
    html = (Path(__file__).parents[1] / "scripts" / "live_setup.html").read_text(encoding="utf-8")
    for cam in ("angle1", "angle0"):
        for attr in ("data-zin", "data-zout", "data-zall"):
            assert f'{attr}="{cam}"' in html
    for key, call in (("zin", "zoomBy(1.5)"), ("zout", "zoomBy(1 / 1.5)"), ("zall", "zoomOut()")):
        assert f"markStage[b.dataset.{key}].{call}" in html
