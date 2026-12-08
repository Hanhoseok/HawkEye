"""5차 촬영(2026-12-02)을 붙인 것들 — 회차별 경로(scripts/shoots.py)와 구역 파일.

영상은 저장소에 없다 (source/). 여기서는 경로와 구역 파일의 약속만 본다.
"""

from __future__ import annotations

import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT))

import dual_eval as DE  # noqa: E402
import shoot3_eval as S3  # noqa: E402
import shoot3_zones as Z  # noqa: E402
import shoots  # noqa: E402
import sync_floor as SF  # noqa: E402


def test_shoot5_points_to_its_own_folders():
    s5 = shoots.get(5)
    assert (s5.angle0.name, s5.angle1.name) == ("4(angle0)", "4(angle1)")
    assert s5.zones.name == s5.labels.name == "store01_shoot5" and s5.sync_out.name == "sync_floor_shoot5"
    assert s5.marker == "yellow"   # 노란 메모지 — calibrate 가 대략 위치 둘레에서 자동으로 다듬는다
    assert len(s5.rough["angle0"]) == len(s5.rough["angle1"]) == len(s5.floor_cm) == 4
    assert shoots.LATEST == 5
    assert len({s.sync_out for s in shoots.SHOOTS.values()}) == len(shoots.SHOOTS)   # 회차마다 캐시 자리가 따로


def test_profile_switch_to_shoot5_and_back():
    try:
        DE.set_profile(5)
        assert DE.SHOOT == 5 and DE.OUT.name == "dual_eval_shoot5"
        assert DE.ZONES.name == DE.LABELS.name == "store01_shoot5" and DE.JUDGE_FILE.name == "store01_shoot5_judge.yaml"
        assert S3.BASE.name == "store01_shoot5" and Z.REGISTER.parent.name == "sync_floor_shoot5" and Z.VIDEOS.name == "4(angle0)"
    finally:
        DE.set_profile(2)
    assert DE.ZONES.name == "store01_dual"


def test_sync_floor_switches_to_shoot5_and_back():
    try:
        SF.set_shoot(5)
        assert SF.CAMS["angle1"].name == "4(angle1)" and SF.OUT.name == "sync_floor_shoot5" and SF.MARKER == "yellow"
        assert SF.FLOOR_CM == list(shoots.get(5).floor_cm)
        assert "5차" in SF.CALIB_NOTE_BY_SHOOT[5]   # 노란 메모지지만 3차 설명 문구를 쓰지 않는다 (cm 를 옮겨 적었다)
    finally:
        SF.set_shoot(3)
    assert SF.MARKER == "yellow" and SF.FLOOR_CM[3] == (64.0, 74.0)


def test_shoot5_zone_files_share_the_shoot3_floor_frame():
    """5차 바닥 지도도 3차 바닥 좌표로 적는다 — 그래야 3차의 구역 cm 를 그대로 쓴다.
    계산대 구역만 키오스크 쪽 끝을 통로 구역의 끝까지 넓혔다 (후속 101 — 5차는 결제하는 자리가 그쪽으로 가 있다)."""
    z3, z5 = shoots.get(3).zones, shoots.get(5).zones
    f3 = yaml.safe_load((z3 / "floor.yaml").read_text(encoding="utf-8"))
    f5 = yaml.safe_load((z5 / "floor.yaml").read_text(encoding="utf-8"))
    p3, p5 = ({z["name"]: z["polygon"] for z in f["zones"]} for f in (f3, f5))
    assert {k: v for k, v in p3.items() if k != "counter"} == {k: v for k, v in p5.items() if k != "counter"}
    (x0, near3), (x1, _), (_, far3), _ = p3["counter"]
    assert p5["counter"] == [[x0, -25.0], [x1, -25.0], [x1, far3], [x0, far3]] and near3 > -25.0
    assert min(y for _, y in p5["aisle"]) <= -25.0 or -25.0 in [y for _, y in p5["aisle"]]     # 통로 구역이 닿는 곳까지
    assert f3["band"] == f5["band"]
    for cam in ("angle0", "angle1"):
        cal = yaml.safe_load((z5 / f"floor_{cam}.yaml").read_text(encoding="utf-8"))["calibration"]
        assert [tuple(p) for p in cal["floor"]] == list(shoots.get(5).floor_cm)
    a1 = yaml.safe_load((z5 / "floor_angle1.yaml").read_text(encoding="utf-8"))["calibration"]
    assert f5["calibration"]["image"] == a1["image"] and f5["calibration"]["floor"] == a1["floor"]


def test_shoot5_lanes_sit_inside_the_tray_and_do_not_overlap_sideways():
    lanes = yaml.safe_load((shoots.get(5).zones / "angle0.yaml").read_text(encoding="utf-8"))
    assert lanes["normalized"] is True and lanes["shelves"][0]["name"] == "shelf"   # 이름 shelf 는 평가 코드가 그대로 찾는다
    assert [z["name"] for z in lanes["zones"]] == ["L1", "L2", "L3"]
    box = lanes["shelves"][0]["box"]
    for z in lanes["zones"]:   # 레인은 받침 상자 안
        assert z["type"] == "SHELF" and len(z["polygon"]) == 4
        assert all(box[0] <= x <= box[2] and box[1] <= y <= box[3] for x, y in z["polygon"])
    # 오른쪽부터 L1 · L2 · L3 이고, 이웃한 레인은 변을 함께 쓴다 (틈도 겹침도 없다)
    by = {z["name"]: z["polygon"] for z in lanes["zones"]}
    for right, left in (("L1", "L2"), ("L2", "L3")):
        assert by[right][0] == by[left][1] and by[right][3] == by[left][2]
        assert min(x for x, _ in by[right]) >= min(x for x, _ in by[left])


def test_live_inputs_use_the_shoots_trusted_lanes_when_none_given():
    """실시간 경로도 레인을 안 주면 그 회차의 믿는 레인만 쓴다 — judge_pair 와 같게 (후속 89). 못 믿는 4차 L3 이 끼면
    fusion.sensor_other_agree 가 그 레인의 '기록 없음'을 '꺼냄 없음'으로 읽는다.
    돌려준 레인으로 센서 입력도 거른다 — 판정 설정에서 뺀 레인의 기록이 들어오면 그 종류를 카메라와 센서가 두 번 센다 (Codex 코드 리뷰 R1)."""
    from datetime import datetime, timezone
    from types import SimpleNamespace

    from src.inputs.live_feeds import sensor_event

    def setup(shoot, sensor=True, lanes=None):
        cfg = SimpleNamespace(fusion=SimpleNamespace(sensor_kinds=dict(shoots.LANE_KIND)), risk=SimpleNamespace())
        DE.set_profile(shoot)
        return DE.live_inputs(cfg, sensor, False, lanes), set(cfg.fusion.sensor_kinds)

    def fed(used):
        """세 레인의 꺼냄 기록 가운데 센서 입력을 지나는 레인."""
        at = datetime(2026, 12, 2, 16, 0, 0, tzinfo=timezone.utc)
        rows = [{"sent": at.timestamp(), "data": {"message_type": "EVENT", "event": "REMOVE", "lane_id": n, "previous_count": 2,
                                                  "current_count": 1, "pc_time": at.isoformat()}} for n in (1, 2, 3)]
        return {e.slot for e in (sensor_event(r, at.timestamp() - 5.0, lanes=used) for r in rows) if e is not None}

    try:
        used, kinds = setup(4)
        assert used == ("L1", "L2") and kinds == {"L1", "L2"} and fed(used) == kinds      # 4차 L3 기록은 입력에서도 빠진다
        used, kinds = setup(5)
        assert used == ("L1", "L2", "L3") and kinds == fed(used) == {"L1", "L2", "L3"}
        used, kinds = setup(4, lanes=("L1", "L2", "L3"))
        assert used == ("L1", "L2", "L3") and kinds == fed(used) == {"L1", "L2", "L3"}    # 준 레인은 그대로
        used, kinds = setup(5, sensor=False)
        assert kinds == set()                                                               # 센서를 안 쓰면 비운다
    finally:
        DE.set_profile(2)
