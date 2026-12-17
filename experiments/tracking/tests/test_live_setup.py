"""실시간 실행 전에 그날의 기준 잡기 (scripts/live_setup.py, 후속 90)."""

from __future__ import annotations

import sys
from pathlib import Path

import cv2
import numpy as np
import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import live_align  # noqa: E402
import live_setup  # noqa: E402

BASE = [(500.0, 700.0), (380.0, 900.0), (1200.0, 680.0), (1300.0, 880.0)]
YELLOW = (60, 215, 235)


def backdrop(seed: int = 1) -> np.ndarray:
    """특징점이 많은 회색 매장 화면 (1920×1080) — 노란색이 없어 바닥 표시와 안 헷갈린다."""
    rng = np.random.default_rng(seed)
    img = np.full((1080, 1920, 3), 120, np.uint8)
    for _ in range(260):
        x, y = int(rng.integers(0, 1900)), int(rng.integers(0, 1060))
        w, h = int(rng.integers(20, 160)), int(rng.integers(20, 120))
        g = int(rng.integers(0, 255))
        if rng.random() < 0.5:
            cv2.rectangle(img, (x, y), (x + w, y + h), (g, g, g), -1)
        else:
            cv2.circle(img, (x, y), w // 2, (g, g, g), -1)
        cv2.putText(img, str(int(rng.integers(0, 9999))), (x, y + 20), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255 - g,) * 3, 2)
    return img


def with_marks(img: np.ndarray, points, size=(46, 34)) -> np.ndarray:
    out = img.copy()
    for x, y in points:
        cv2.rectangle(out, (int(x - size[0] / 2), int(y - size[1] / 2)), (int(x + size[0] / 2), int(y + size[1] / 2)), YELLOW, -1)
    return out


def shifted(img: np.ndarray, dx: float, dy: float) -> np.ndarray:
    return cv2.warpAffine(img, np.float32([[1, 0, dx], [0, 1, dy]]), (img.shape[1], img.shape[0]), borderValue=(120, 120, 120))


def moved(points, dx, dy):
    return [(x + dx, y + dy) for x, y in points]


class FakeCapture:
    """장면마다 다른 자리에 사람(검은 상자)이 지나가는 가짜 영상."""

    def __init__(self, base: np.ndarray, frames: int) -> None:
        self.base, self.frames, self.i = base, frames, 0

    def read(self):
        if self.i >= self.frames:
            return False, None
        frame = self.base.copy()
        x = (self.i * 7) % (frame.shape[1] - 10)
        frame[10:40, x:x + 10] = 0
        self.i += 1
        return True, frame

    def get(self, _prop):
        return 30.0

    def release(self):
        pass


def test_grab_takes_the_median_and_drops_a_passerby():
    base = np.full((60, 160, 3), 90, np.uint8)
    got = live_setup.grab("video.mp4", seconds=2.0, count=5, opener=lambda src: FakeCapture(base, 200))
    assert np.array_equal(got, base)                       # 지나가던 상자가 지워졌다
    first = live_setup.grab("video.mp4", seconds=0, opener=lambda src: FakeCapture(base, 200))
    assert not np.array_equal(first, base) and first[20, 0, 0] == 0     # 첫 장면 그대로
    assert live_setup.grab("video.mp4", opener=lambda src: FakeCapture(base, 0), tries=2) is None


def test_marks_that_agree_with_the_alignment_confirm_it():
    ref = with_marks(backdrop(), BASE)
    s = live_setup.setup_camera("angle1", shifted(ref, 25, -10), ref, BASE, "yellow")
    assert s.floor_from == "align" and s.checked and s.gap < 1.0
    assert np.allclose(s.marks, moved(BASE, 25, -10), atol=1.0)
    back = cv2.perspectiveTransform(np.float32(s.marks).reshape(-1, 1, 2), s.point_h).reshape(-1, 2)
    assert np.allclose(back, BASE, atol=1.0)               # 바닥 위의 점 → 회차 기준 화면
    assert "4점 찾음" in s.line()


def test_marks_that_disagree_stop_until_a_person_says_which_is_true():
    ref = with_marks(backdrop(), BASE)
    today = with_marks(shifted(backdrop(), 25, -10), moved(BASE, 25 + 30, -10))    # 표시만 30px 다른 자리
    with pytest.raises(SystemExit) as e:
        live_setup.setup_camera("angle0", today, ref, BASE, "yellow")
    assert "--floor-from marks" in str(e.value) and "--floor-from align" in str(e.value) and "30" in str(e.value)
    by_align = live_setup.setup_camera("angle0", today, ref, BASE, "yellow", floor_from="align")
    assert by_align.floor_from == "align" and not by_align.checked
    assert np.allclose(by_align.marks, moved(BASE, 25, -10), atol=1.5)
    by_marks = live_setup.setup_camera("angle0", today, ref, BASE, "yellow", floor_from="marks")
    assert by_marks.floor_from == "marks" and np.allclose(by_marks.marks, moved(BASE, 55, -10), atol=1.5)
    back = cv2.perspectiveTransform(np.float32(by_marks.marks).reshape(-1, 1, 2), by_marks.point_h).reshape(-1, 2)
    assert np.allclose(back, BASE, atol=1e-3)


def test_no_marks_falls_back_to_alignment_alone():
    ref = with_marks(backdrop(), BASE)
    s = live_setup.setup_camera("angle1", shifted(backdrop(), 12, 6), ref, BASE, "yellow")      # 표시를 떼어 낸 뒤
    assert s.floor_from == "align" and s.found is None and not s.checked and "검산 없음" in s.line()
    white = live_setup.setup_camera("angle1", shifted(ref, 12, 6), ref, BASE, "white")
    assert white.floor_from == "align" and white.found is None and any("흰 테이프" in n for n in white.notes)
    with pytest.raises(SystemExit) as e:
        live_setup.setup_camera("angle1", shifted(backdrop(), 12, 6), ref, BASE, "yellow", floor_from="marks")
    assert "--mark-points" in str(e.value)


def test_another_view_stops_and_marks_can_still_fix_the_floor():
    ref = with_marks(backdrop(1), BASE)
    with pytest.raises(SystemExit) as e:
        live_setup.setup_camera("angle0", backdrop(2), ref, BASE, "yellow")
    assert "--floor-from marks" in str(e.value) and "--lanes" in str(e.value)
    given = moved(BASE, 200, -80)
    s = live_setup.setup_camera("angle0", backdrop(2), ref, BASE, "yellow", floor_from="marks", given=given)
    assert s.align is None and s.floor_from == "marks" and s.marks == given and not s.checked


def test_a_mark_cut_by_the_frame_edge_is_left_out_of_the_check(monkeypatch):
    ref = with_marks(backdrop(), BASE)
    off = moved(BASE, 25, -10)
    off[1] = (off[1][0], off[1][1] + 11)                   # 잘린 표시는 가운데가 11px 어긋나게 어림됐다
    monkeypatch.setattr(live_setup, "find_marks", lambda frame, near, marker: (off, ["P2: 화면 아래 끝에 잘림"], {1}))
    s = live_setup.setup_camera("angle0", shifted(ref, 25, -10), ref, BASE, "yellow")
    assert s.checked and s.gap < 1.5 and s.floor_from == "align"
    monkeypatch.setattr(live_setup, "find_marks", lambda frame, near, marker: (off, [], set()))
    with pytest.raises(SystemExit):
        live_setup.setup_camera("angle0", shifted(ref, 25, -10), ref, BASE, "yellow")


def test_parse_points():
    assert live_setup.parse_points("1,2;3,4;5,6;7.5,8") == [(1.0, 2.0), (3.0, 4.0), (5.0, 6.0), (7.5, 8.0)]
    with pytest.raises(ValueError):
        live_setup.parse_points("1,2;3,4")


def base_zones(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    norm = [[x / 1920, y / 1080] for x, y in BASE]
    cm = [[0, 0], [64, 0], [0, 74], [64, 74]]
    dump = lambda name, d: (folder / name).write_text(yaml.safe_dump(d, allow_unicode=True), encoding="utf-8")
    dump("floor.yaml", {"camera": "angle1", "note": "바탕", "band": {"start": -10.0, "end": 90.0},
                        "calibration": {"image": norm, "floor": cm},
                        "zones": [{"name": "shelf", "type": "SHELF", "polygon": [[0, 0], [60, 0], [60, 70], [0, 70]]}],
                        "ignore_image": []})
    dump("floor_angle0.yaml", {"camera": "angle0", "calibration": {"image": norm, "floor": cm}, "zones": []})
    dump("angle0.yaml", {"reference": "area_setting", "normalized": True,
                         "shelves": [{"name": "shelf", "box": [0.5, 0.3, 0.6, 0.4], "zone": "shelf"}],
                         "zones": [{"name": "L1", "type": "SHELF", "polygon": [[0.5, 0.3], [0.6, 0.3], [0.6, 0.4]]}]})
    dump("band_map.yaml", {"band_map": [0.9, 0.05], "note": "시험"})
    return folder


def camera_setup(camera: str, dx: float, dy: float, floor_from: str = "align", marks=None, aligned: bool = True):
    h = np.array([[1, 0, -dx], [0, 1, -dy], [0, 0, 1.0]])   # 그날 화면 → 기준 화면
    align = live_align.Alignment(h, 500, 600, float(np.hypot(dx, dy))) if aligned else None
    expected = moved(BASE, dx, dy) if aligned else None
    return live_setup.CameraSetup(camera, np.full((1080, 1920, 3), 100, np.uint8), align, 500, 600, list(BASE), expected,
                                  marks, None, floor_from, list(marks if floor_from == "marks" else expected))


def test_build_zones_makes_a_base_folder_for_today(tmp_path):
    base = base_zones(tmp_path / "base")
    marks0 = moved(BASE, 96, 54)
    out = live_setup.build_zones(base, tmp_path / "today" / "zones", camera_setup("angle1", 19.2, 0),
                                 camera_setup("angle0", 0, 10.8, "marks", marks0))
    read = lambda name: yaml.safe_load((out / name).read_text(encoding="utf-8"))
    floor = read("floor.yaml")
    assert np.allclose(floor["calibration"]["image"], [[(x + 19.2) / 1920, y / 1080] for x, y in BASE], atol=1e-4)
    assert floor["zones"][0]["polygon"][2] == [60, 70] and "맞추기" in floor["note"]      # 바닥 구역(cm)은 그대로
    detail = read("angle0.yaml")
    assert detail["zones"][0]["polygon"][0] == pytest.approx([0.5, 0.31]) and detail["reference"] == "live_setup"
    assert detail["shelves"][0]["box"] == pytest.approx([0.5, 0.31, 0.6, 0.41])
    floor0 = read("floor_angle0.yaml")
    assert np.allclose(floor0["calibration"]["image"], [[x / 1920, y / 1080] for x, y in marks0], atol=1e-4)
    assert "표시" in floor0["note"] and read("band_map.yaml")["band_map"] == [0.9, 0.05]
    from src.zones.floor import FloorMap
    assert FloorMap.load(out / "floor.yaml").to_floor((BASE[1][0] + 19.2) / 1920, BASE[1][1] / 1080) == pytest.approx((64, 0), abs=0.1)


def test_two_steps_give_the_same_zones_as_one_step(tmp_path):
    """그날의 기준으로 한 번, 실행할 때 한 번 — 두 번 옮긴 구역이 한 번에 옮긴 것과 같다 (선반 상자가 커지지 않는다)."""
    import clip_inputs

    def turn(deg, dx, dy):
        c, s = np.cos(np.radians(deg)), np.sin(np.radians(deg))
        return np.array([[c, -s, dx], [s, c, dy], [0, 0, 1.0]])

    base = base_zones(tmp_path / "base")
    to_base, to_today = turn(3.0, 40, -20), turn(-2.0, -15, 30)      # 그날 화면 → 회차 기준, 영상 → 그날 화면
    align = live_align.Alignment(to_base, 500, 600, 40.0)
    marks = live_setup._move(BASE, to_base)
    cam = lambda name: live_setup.CameraSetup(name, np.zeros((1080, 1920, 3), np.uint8), align, 500, 600, list(BASE), marks, None,
                                              None, "align", list(marks))
    today = live_setup.build_zones(base, tmp_path / "today", cam("angle1"), cam("angle0"))
    two = clip_inputs.make_pair_zones("_two", tmp_path / "out", today, hs=(to_today, to_today))
    one = clip_inputs.make_pair_zones("_one", tmp_path / "out", base, hs=(to_base @ to_today, to_base @ to_today))
    read = lambda d, name: yaml.safe_load((d / name).read_text(encoding="utf-8"))
    a, b = read(two, "angle0.yaml"), read(one, "angle0.yaml")
    assert a["shelves"][0]["box"] == pytest.approx(b["shelves"][0]["box"], abs=2e-5) and "quad" not in a["shelves"][0]
    assert np.allclose(a["zones"][0]["polygon"], b["zones"][0]["polygon"], atol=2e-5)
    assert np.allclose(a["floor_calibration"]["image"], b["floor_calibration"]["image"], atol=2e-5)
    assert np.allclose(read(two, "floor.yaml")["calibration"]["image"], read(one, "floor.yaml")["calibration"]["image"], atol=2e-5)


def test_build_zones_needs_redrawn_lanes_when_the_detail_camera_is_not_aligned(tmp_path):
    base = base_zones(tmp_path / "base")
    lost = camera_setup("angle0", 0, 0, "marks", moved(BASE, 300, -100), aligned=False)
    with pytest.raises(SystemExit) as e:
        live_setup.build_zones(base, tmp_path / "a", camera_setup("angle1", 5, 5), lost)
    assert "--lanes" in str(e.value)
    drawn = tmp_path / "drawn.yaml"
    drawn.write_text(yaml.safe_dump({"shelves": [{"name": "shelf", "box": [0.1, 0.1, 0.2, 0.2]}],
                                     "zones": [{"name": "L1", "type": "SHELF", "polygon": [[0.1, 0.1], [0.2, 0.1], [0.2, 0.2]]}]}),
                     encoding="utf-8")
    out = live_setup.build_zones(base, tmp_path / "b", camera_setup("angle1", 5, 5), lost, drawn)
    assert yaml.safe_load((out / "angle0.yaml").read_text(encoding="utf-8"))["zones"][0]["polygon"][0] == [0.1, 0.1]


def test_run_saves_a_setup_that_can_be_loaded_again(tmp_path):
    import shoots

    s = shoots.get(3)                                      # 노란 메모지 회차 — 구역 파일은 저장소에 있다
    marks = {cam: live_setup.base_marks(s.zones, cam) for cam in live_setup.CAMERAS}
    ref_dir = tmp_path / "ref"
    refs = {cam: with_marks(backdrop(3 + i), marks[cam]) for i, cam in enumerate(live_setup.CAMERAS)}
    for cam, img in refs.items():
        live_align.write_image(ref_dir / f"{cam}.png", img)
    today = {"cam-a": shifted(refs["angle1"], 20, -15), "cam-b": shifted(refs["angle0"], -18, -12)}
    said: list[str] = []
    folder = live_setup.run(3, {"angle1": "cam-a", "angle0": "cam-b"}, name="t1", home=tmp_path / "home", reference=ref_dir,
                            report=said.append, grabber=lambda source, seconds: today[source])
    assert folder == tmp_path / "home" / "t1" and (tmp_path / "home" / "latest.txt").read_text(encoding="utf-8") == "t1"
    for name in ("angle1.png", "angle0.png", "check_angle1.jpg", "check_angle0.jpg", "setup.json",
                 "zones/floor.yaml", "zones/angle0.yaml", "zones/floor_angle0.yaml"):
        assert (folder / name).exists(), name
    got = live_setup.load_setup(live_setup.resolve("latest", tmp_path / "home"))
    assert got["shoot"] == 3 and got["zones"] == folder / "zones"
    cam0 = got["cameras"]["angle0"]
    assert cam0["floor_from"] == "align" and cam0["point_h"].shape == (3, 3)
    assert np.allclose(cam0["marks"], moved(marks["angle0"], -18, -12), atol=1.5)
    assert any("angle0" in line and "px" in line for line in said)
    assert live_setup.resolve(str(folder)) == folder
    with pytest.raises(SystemExit):
        live_setup.resolve("없는이름", tmp_path / "home")


def test_detail_point_reads_through_the_setup_of_the_day():
    import dual_eval

    try:
        dual_eval.set_profile(4)
        to_base = np.array([[1, 0, -192.0], [0, 1, 0], [0, 0, 1.0]])     # 그날 화면이 회차 기준보다 192px 오른쪽
        dual_eval.set_live_alignment(np.eye(3), np.eye(3), to_base)
        point = dual_eval.detail_point_for(dual_eval.BASE_PAIR)
        assert point((950, 100, 970, 500), 1920) == pytest.approx((960 - 192) / 1920)
        dual_eval.set_live_alignment()
        assert dual_eval.RUN.live_point_h0 is None
        assert dual_eval.detail_point_for(dual_eval.BASE_PAIR)((950, 100, 970, 500), 1920) == pytest.approx(0.5)
    finally:
        dual_eval.set_live_alignment()
        dual_eval.set_profile(2)
