"""실시간 카메라 자리 맞추기 (scripts/live_align.py, 후속 88)."""

from __future__ import annotations

import sys
from pathlib import Path

import cv2
import numpy as np
import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import live_align  # noqa: E402

POINTS = [(322, 833), (245, 1024), (1094, 755), (1153, 905)]


def scene(seed: int = 1) -> np.ndarray:
    """특징점이 많은 가짜 매장 화면 (1920×1080) — 무늬가 있는 사각형 · 원 · 글자."""
    rng = np.random.default_rng(seed)
    img = np.full((1080, 1920, 3), 120, np.uint8)
    for _ in range(260):
        x, y = int(rng.integers(0, 1900)), int(rng.integers(0, 1060))
        w, h = int(rng.integers(20, 160)), int(rng.integers(20, 120))
        color = tuple(int(v) for v in rng.integers(0, 255, 3))
        if rng.random() < 0.5:
            cv2.rectangle(img, (x, y), (x + w, y + h), color, -1)
        else:
            cv2.circle(img, (x, y), w // 2, color, -1)
        cv2.putText(img, str(int(rng.integers(0, 9999))), (x, y + 20), cv2.FONT_HERSHEY_SIMPLEX, 0.8,
                    tuple(255 - c for c in color), 2)
    return img


def shifted(img: np.ndarray, dx: float, dy: float) -> np.ndarray:
    """카메라가 돌아가 화면이 (dx, dy) 만큼 밀린 장면."""
    return cv2.warpAffine(img, np.float32([[1, 0, dx], [0, 1, dy]]), (img.shape[1], img.shape[0]), borderValue=(120, 120, 120))


def test_moved_px_of_a_shift():
    h = np.array([[1, 0, -12.0], [0, 1, 5.0], [0, 0, 1]])   # 영상 → 기준: 영상이 (+12, -5) 밀려 있다
    assert live_align.moved_px(h, POINTS) == pytest.approx(13.0, abs=1e-3)
    assert live_align.moved_px(h, POINTS, base=h) == pytest.approx(0.0, abs=1e-6)
    assert live_align.moved_px(np.eye(3), POINTS) == 0.0


def test_align_finds_the_shift():
    ref = scene()
    got, inliers, matches = live_align.align(ref, shifted(ref, 30, -14), POINTS)
    assert got is not None and inliers >= 100
    assert got.moved == pytest.approx(float(np.hypot(30, 14)), abs=1.0)
    # 영상 픽셀 → 기준 화면 픽셀: 밀린 만큼 되돌린다
    back = cv2.perspectiveTransform(np.float32([[[500 + 30, 400 - 14]]]), got.h).reshape(2)
    assert back == pytest.approx([500, 400], abs=1.0)


def test_align_accepts_another_frame_size():
    ref = scene()
    small = cv2.resize(shifted(ref, 20, 10), (1280, 720), interpolation=cv2.INTER_AREA)
    got, _, _ = live_align.align(ref, small, POINTS)
    assert got is not None and got.moved == pytest.approx(float(np.hypot(20, 10)), abs=2.0)


def test_align_fails_on_another_view():
    got, inliers, _ = live_align.align(scene(1), scene(2), POINTS)
    assert got is None and inliers < 100


def test_reference_frame_reads_saved_png_and_says_what_is_missing(tmp_path):
    img = scene()[:108, :192].copy()
    live_align.write_image(tmp_path / "한글 폴더" / "angle0.png", img)
    assert np.array_equal(live_align.reference_frame(tmp_path / "한글 폴더", "angle0"), img)
    with pytest.raises(SystemExit) as e:
        live_align.reference_frame(tmp_path, "angle1", tmp_path / "area_setting.mp4")
    assert "angle1.png" in str(e.value) and "--no-align" in str(e.value)


def test_move_watch_warns_only_when_moved_or_lost():
    ref = scene()
    start, _, _ = live_align.align(ref, shifted(ref, 10, 0), POINTS)
    said: list[str] = []
    watch = live_align.MoveWatch("angle0", ref, start, POINTS, every_s=60.0, report=said.append)
    watch.check(shifted(ref, 11, 1))          # 거의 그대로 (5px 안)
    assert said == [] and watch.warnings == 0
    watch.check(shifted(ref, 40, 0))          # 30px 움직임
    assert len(said) == 1 and "움직였다" in said[0] and "30" in said[0]
    watch.check(scene(2))                     # 다른 곳을 본다
    assert len(said) == 2 and "못 맞춤" in said[1] and watch.warnings == 2 and watch.checks == 3


def test_move_watch_checks_on_schedule():
    ref = scene()
    start, _, _ = live_align.align(ref, ref, POINTS)
    now = {"t": 0.0}
    watch = live_align.MoveWatch("angle1", ref, start, POINTS, every_s=60.0, report=lambda s: None, clock=lambda: now["t"])
    watch.note(ref)
    assert watch.checks == 0 and not watch.busy          # 아직 때가 아니다
    now["t"] = 61.0
    watch.busy = True                                    # 앞 확인이 안 끝났다
    watch.note(ref)
    assert watch.checks == 0
    watch.busy = False
    watch.note(None)                                     # 사진이 없는 장면
    assert watch.checks == 0 and watch.next_at == 60.0


def test_zones_follow_the_live_alignment(tmp_path):
    """실시간에 맞춘 자리만큼 구역이 옮겨진다 — 채점과 같은 함수(make_pair_zones)에 값을 직접 준다."""
    import shoot3_eval

    base = tmp_path / "base"
    base.mkdir()
    (base / "floor.yaml").write_text(yaml.safe_dump({"calibration": {"image": [[0.5, 0.5], [0.6, 0.5], [0.6, 0.6], [0.5, 0.6]],
                                                                     "floor": [[0, 0], [1, 0], [1, 1], [0, 1]]}}), encoding="utf-8")
    (base / "angle0.yaml").write_text(yaml.safe_dump({"shelves": [{"name": "s", "box": [0.2, 0.2, 0.4, 0.4]}],
                                                      "zones": [{"name": "L1", "polygon": [[0.2, 0.2], [0.4, 0.2], [0.4, 0.4]]}]}),
                                      encoding="utf-8")
    shift = lambda dx, dy: np.array([[1, 0, -dx], [0, 1, -dy], [0, 0, 1.0]])   # 영상이 (dx, dy) 밀려 있다
    same = shoot3_eval.make_pair_zones("_same", tmp_path / "out", base, hs=(np.eye(3), np.eye(3)))
    moved = shoot3_eval.make_pair_zones("_moved", tmp_path / "out", base, hs=(shift(19.2, 0), shift(0, 10.8)))
    read = lambda d, name: yaml.safe_load((d / name).read_text(encoding="utf-8"))
    assert read(same, "angle0.yaml")["zones"][0]["polygon"][0] == pytest.approx([0.2, 0.2])
    assert read(moved, "angle0.yaml")["zones"][0]["polygon"][0] == pytest.approx([0.2, 0.21])       # 10.8px = 화면 높이의 1%
    assert read(moved, "angle0.yaml")["shelves"][0]["box"] == pytest.approx([0.2, 0.21, 0.4, 0.41])
    assert read(moved, "floor.yaml")["calibration"]["image"][0] == pytest.approx([0.51, 0.5])       # 19.2px = 화면 폭의 1%
