"""매장에서 놓은 것으로 기준 잡기 · 세팅 화면의 서버 (scripts/live_setup.py · live_setup_serve.py, 후속 91)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import live_setup  # noqa: E402
import live_setup_serve  # noqa: E402
import shoots  # noqa: E402
from src.zones.floor import FloorMap  # noqa: E402

W, H = live_setup.SIZE
load = lambda p: yaml.safe_load(Path(p).read_text(encoding="utf-8"))


def base(shoot: int = 4):
    zones = shoots.get(shoot).zones
    floor = load(zones / "floor.yaml")
    marks = {cam: live_setup.base_marks(zones, cam) for cam in live_setup.CAMERAS}
    return zones, floor, marks, [tuple(p) for p in floor["calibration"]["floor"]]


def zone_names(floor: dict, x: float, y: float) -> set[str]:
    """화면 비율 (x, y) 의 발이 들어가는 바닥 구역 이름."""
    cal = floor["calibration"]
    fm = FloorMap("t", [tuple(p) for p in cal["image"]], [tuple(p) for p in cal["floor"]])
    if not fm.on_floor_side(x, y):
        return set()
    p = fm.to_floor(x, y)
    return {z["name"] for z in floor["zones"] if cv2.pointPolygonTest(np.float32(z["polygon"]), p, False) >= 0}


def screen_points(n: int = 400, seed: int = 3):
    rng = np.random.default_rng(seed)
    return [(float(x), float(y)) for x, y in zip(rng.uniform(0.02, 0.98, n), rng.uniform(0.3, 0.98, n))]


@pytest.mark.parametrize("shoot", [3, 4, 5])
def test_order_marks_matches_every_shoot(shoot):
    zones = shoots.get(shoot).zones
    for cam in live_setup.CAMERAS:
        marks = live_setup.base_marks(zones, cam)
        for order in ([3, 0, 2, 1], [1, 3, 0, 2], [2, 1, 3, 0]):
            got = live_setup.order_marks(cam, [marks[i] for i in order])
            assert np.allclose(got, marks)
    # 두 카메라 모두 바닥을 위에서 보므로 P1→P2→P4→P3 로 도는 방향이 같다 (번호가 엇갈렸는지 보는 근거)
    assert live_setup._turn(live_setup.base_marks(zones, "angle1")) * live_setup._turn(live_setup.base_marks(zones, "angle0")) > 0


def test_rect_floor():
    assert live_setup.rect_floor(60, 90) == [[0.0, 0.0], [60.0, 0.0], [0.0, 90.0], [60.0, 90.0]]
    with pytest.raises(ValueError):
        live_setup.rect_floor(0, 90)


def test_zone_on_screen_keeps_membership():
    _, floor, _, _ = base(4)
    cal = floor["calibration"]
    fm = FloorMap("t", [tuple(p) for p in cal["image"]], [tuple(p) for p in cal["floor"]])
    for z in floor["zones"]:
        poly = live_setup.zone_on_screen(fm, z["polygon"])
        assert len(poly) >= 3
        assert all(-0.1001 <= x <= 1.1001 and -0.1001 <= y <= 1.1001 for x, y in poly)
        for x, y in screen_points():
            if not fm.on_floor_side(x, y):
                continue
            in_cm = cv2.pointPolygonTest(np.float32(z["polygon"]), fm.to_floor(x, y), True)
            if abs(in_cm) < 1.0:   # 경계에서 1cm 안은 반올림에 달렸다
                continue
            assert (cv2.pointPolygonTest(np.float32(poly), (x, y), False) >= 0) == (in_cm > 0), (z["name"], x, y)


@pytest.mark.parametrize("cm_kind", ["same", "rect"])
def test_day_zones_keep_zones_on_the_picture(tmp_path, cm_kind):
    zones, floor, marks, cm = base(4)
    prop = live_setup.propose(zones)
    if cm_kind == "rect":   # 새 틀 (놓은 4개가 정한 cm) — 구역은 화면에 그대로 있어야 한다
        cm = live_setup.rect_floor(55.0, 85.0)
    assert live_setup.check_day(marks, cm, prop["floor_zones"], prop["detail"]) == ([], [])
    out = live_setup.day_zones(tmp_path / "zones", marks, cm, prop["floor_zones"], prop["detail"])
    day = load(out / "floor.yaml")
    assert day["calibration"]["floor"] == [[round(x, 1), round(y, 1)] for x, y in cm]
    assert day["band"]["end"] - day["band"]["start"] == live_setup.BAND_CM
    differ = sum(zone_names(floor, x, y) != zone_names(day, x, y) for x, y in screen_points())
    assert differ <= 4   # 구역 경계 바로 위의 점만 (cm 를 0.1 로 반올림)
    detail = load(out / "angle0.yaml")
    assert [z["name"] for z in detail["zones"]] == ["L1", "L2", "L3"]
    assert len(detail["shelves"][0]["quad"]) == 4 and len(detail["shelves"][0]["box"]) == 4
    assert len(load(out / "band_map.yaml")["band_map"]) == 2
    assert load(out / "floor_angle0.yaml")["calibration"]["floor"] == day["calibration"]["floor"]

    import clip_inputs
    made = clip_inputs.make_pair_zones("_base", tmp_path / "pairs", out, hs=(np.eye(3), np.eye(3)))   # 실행할 때 읽는 꼴
    assert load(made / "angle0.yaml")["floor_calibration"]["floor"] == day["calibration"]["floor"]


def test_misplaced_marks_do_not_move_zones(tmp_path):
    """표시가 적은 cm 와 다른 자리에 놓여도 (3cm) 화면 위의 구역은 그대로다 — cm 로 적어 둔 구역이면 밀린다.
    크게 어긋나면 (10cm, 비틀린 꼴) 지평선이 구역 안으로 내려와 저장 전 검사가 막는다."""
    zones, floor, marks, cm = base(4)
    cal = floor["calibration"]
    fm = FloorMap("t", [tuple(p) for p in cal["image"]], [tuple(p) for p in cal["floor"]])
    twist = [(8.0, -6.0), (-7.0, 7.0), (6.0, 8.0), (-9.0, -4.0)]
    placed = lambda k: {"angle1": [(u * W, v * H) for u, v in (fm.to_image(x + k * ex, y + k * ey) for (x, y), (ex, ey) in zip(cm, twist))],
                        "angle0": marks["angle0"]}
    prop = live_setup.propose(zones)
    assert any("지평선" in e for e in live_setup.check_day(placed(1.0), cm, prop["floor_zones"], prop["detail"])[0])
    off = placed(0.3)
    assert live_setup.check_day(off, cm, prop["floor_zones"], prop["detail"])[0] == []
    day = load(live_setup.day_zones(tmp_path / "day", off, cm, prop["floor_zones"], prop["detail"]) / "floor.yaml")
    moved = dict(floor, calibration={"image": day["calibration"]["image"], "floor": cal["floor"]})   # 구역을 cm 로 둔 경우
    pts = screen_points()
    assert sum(zone_names(floor, x, y) != zone_names(day, x, y) for x, y in pts) <= 4
    assert sum(zone_names(floor, x, y) != zone_names(moved, x, y) for x, y in pts) > 20


def test_check_day_refuses_what_cannot_work():
    zones, _, marks, cm = base(4)
    prop = live_setup.propose(zones)
    ok = lambda **kw: live_setup.check_day(kw.get("marks", marks), kw.get("cm", cm), kw.get("zones", prop["floor_zones"]),
                                           kw.get("detail", prop["detail"]))[0]
    assert ok() == []
    assert "4개" in ok(marks={"angle1": marks["angle1"][:3], "angle0": marks["angle0"]})[0]
    a1 = marks["angle1"]
    assert "네모" in ok(marks={"angle1": [a1[0], a1[1], a1[3], a1[2]], "angle0": marks["angle0"]})[0]   # 번호가 엇갈림
    flipped = [a1[1], a1[0], a1[3], a1[2]]   # 좌우가 뒤집힌 번호 — 다른 화면과 도는 방향이 반대
    assert "도는 방향" in ok(marks={"angle1": flipped, "angle0": marks["angle0"]})[0]
    sky = [dict(z, polygon=[[0.5, 0.01]] + z["polygon"][1:]) if z["name"] == "door" else z for z in prop["floor_zones"]]
    assert any("지평선" in e for e in ok(zones=sky))
    assert any("shelf" in e for e in ok(zones=[z for z in prop["floor_zones"] if z["name"] != "shelf"]))
    assert any("레인" in e for e in ok(detail=dict(prop["detail"], zones=[])))
    twice = prop["detail"]["zones"] + [dict(prop["detail"]["zones"][0])]
    assert any("겹친다" in e for e in ok(detail=dict(prop["detail"], zones=twice)))


def test_things_changed_and_snap():
    rng = np.random.default_rng(5)
    before = np.full((H, W, 3), 110, np.uint8)
    for _ in range(300):
        x, y, g = int(rng.integers(0, W - 80)), int(rng.integers(0, H - 60)), int(rng.integers(40, 220))
        cv2.rectangle(before, (x, y), (x + int(rng.integers(15, 80)), y + int(rng.integers(15, 60))), (g, g, g), -1)
    after, spots = before.copy(), [(520, 640), (900, 610), (480, 930), (1010, 960)]
    for x, y in spots:
        cv2.rectangle(after, (x - 14, y - 10), (x + 14, y + 10), (40, 60, 235), -1)
    things = live_setup.things_changed(before, after)
    for x, y in spots:
        got = live_setup.snap((x + 12, y - 9), things)
        assert np.hypot(got[0] - x, got[1] - y) < 3.0
    assert live_setup.snap((100.0, 100.0), things) == (100.0, 100.0)   # 둘레에 달라진 것이 없으면 짚은 그대로


class FakeProc:
    def __init__(self):
        self.code = None

    def poll(self):
        return self.code

    def terminate(self):
        self.code = -15

    def wait(self, timeout=None):
        return self.code


@pytest.fixture
def wizard(tmp_path):
    zones, _, marks, _ = base(4)
    frames = {"angle1": np.full((H, W, 3), 90, np.uint8), "angle0": np.full((H, W, 3), 140, np.uint8)}
    launched = []

    def launcher(cmd, log):
        launched.append(cmd)
        Path(log).write_text("카메라 자리 angle1: 기준 화면에서 0.0px\n", encoding="utf-8")
        return FakeProc()

    w = live_setup_serve.Wizard(4, {"angle1": "cam1", "angle0": "cam2"}, home=tmp_path, run_args=["--device", "cpu"],
                                reference=tmp_path / "no_ref", grabber=lambda source, seconds: frames["angle1" if source == "cam1" else "angle0"],
                                launcher=launcher)
    w.launched, w.base_marks = launched, marks
    return w


def call(w, method, path, body=None):
    code, kind, data = live_setup_serve.handle(w, method, path, body)
    return code, (json.loads(data) if kind.startswith("application/json") else data)


def test_wizard_from_grab_to_start(wizard, tmp_path):
    assert call(wizard, "GET", "/")[0] == 200
    assert call(wizard, "GET", "/frame/placed/angle1.jpg")[0] == 404
    assert call(wizard, "POST", "/api/save", {})[0] == 400          # 놓은 장면 없이 저장 못 함
    assert call(wizard, "POST", "/api/start", {})[0] == 400         # 저장 없이 시작 못 함
    assert call(wizard, "POST", "/api/grab", {"what": "empty"})[0] == 200
    code, state = call(wizard, "POST", "/api/grab", {"what": "placed"})
    assert code == 200 and state["proposal"]["moved"] == {"angle1": False, "angle0": False}   # 기준 화면이 없어 그대로 둠
    assert call(wizard, "GET", "/frame/placed/angle0.jpg?t=1")[0] == 200

    marks = {}
    for cam in live_setup.CAMERAS:
        code, got = call(wizard, "POST", "/api/marks", {"camera": cam, "points": wizard.base_marks[cam][::-1]})
        assert code == 200 and np.allclose(got["points"], wizard.base_marks[cam])
        marks[cam] = got["points"]
    body = {"marks": marks, "rect": {"width": 0, "depth": 80}, **state["proposal"]}
    assert call(wizard, "POST", "/api/save", body)[1]["ok"] is False
    code, saved = call(wizard, "POST", "/api/save", dict(body, rect={"width": 55, "depth": 85}))
    assert code == 200 and saved["ok"], saved

    setup = live_setup.load_setup(live_setup.resolve("latest", tmp_path))
    assert setup["folder"].name == saved["name"] and setup["shoot"] == 4 and setup["own_floor"]
    assert np.allclose(setup["cameras"]["angle0"]["point_h"], np.eye(3))   # band_map 이 그날 화면 좌표라 한 번 더 옮기지 않는다
    assert (setup["zones"] / "floor.yaml").exists() and (setup["folder"] / "check_angle1.jpg").exists()
    assert call(wizard, "GET", "/check/angle1.jpg")[0] == 200

    code, run = call(wizard, "POST", "/api/start", {})
    assert code == 200 and run["running"] and run["log"]
    cmd = wizard.launched[0]
    assert cmd[cmd.index("--setup") + 1] == saved["name"] and "angle1=cam1" in cmd and cmd[-2:] == ["--device", "cpu"]
    assert call(wizard, "POST", "/api/start", {})[0] == 400         # 두 번 띄우지 않는다
    assert call(wizard, "POST", "/api/stop", {})[1]["running"] is False
    assert call(wizard, "GET", "/api/nothing")[0] == 404


def test_server_keeps_the_connection(wizard):
    """응답마다 연결을 끊지 않는다 — 끊으면 안드로이드 웹뷰가 길이가 안 맞는다며 화면을 안 연다 (후속 92)."""
    import http.client
    import threading
    from http.server import ThreadingHTTPServer

    server = ThreadingHTTPServer(("127.0.0.1", 0), live_setup_serve.make_handler(wizard))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
        for path in ("/", "/api/state", "/api/nothing"):          # 한 연결로 세 번
            conn.request("GET", path)
            r = conn.getresponse()
            data = r.read()
            assert r.version == 11 and not r.will_close
            assert int(r.getheader("Content-Length")) == len(data) > 0
        conn.request("POST", "/api/marks", body=b"{}", headers={"Content-Type": "application/json"})
        r = conn.getresponse()
        assert r.status == 400 and int(r.getheader("Content-Length")) == len(r.read())
        conn.close()
    finally:
        server.shutdown()
        server.server_close()
