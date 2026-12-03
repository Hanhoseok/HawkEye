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
    """5차 바닥 지도도 3차 바닥 좌표로 적는다 — 그래야 3차의 구역 cm 를 그대로 쓴다."""
    z3, z5 = shoots.get(3).zones, shoots.get(5).zones
    f3 = yaml.safe_load((z3 / "floor.yaml").read_text(encoding="utf-8"))
    f5 = yaml.safe_load((z5 / "floor.yaml").read_text(encoding="utf-8"))
    assert {z["name"]: z["polygon"] for z in f3["zones"]} == {z["name"]: z["polygon"] for z in f5["zones"]}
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
    fusion.sensor_other_agree 가 그 레인의 '기록 없음'을 '꺼냄 없음'으로 읽는다."""
    from types import SimpleNamespace

    def kinds(shoot, sensor=True, lanes=None):
        cfg = SimpleNamespace(fusion=SimpleNamespace(sensor_kinds=dict(shoots.LANE_KIND)), risk=SimpleNamespace())
        DE.set_profile(shoot)
        DE.live_inputs(cfg, sensor, False, lanes)
        return set(cfg.fusion.sensor_kinds)

    try:
        assert kinds(4) == {"L1", "L2"} and kinds(5) == {"L1", "L2", "L3"}
        assert kinds(4, lanes=("L1", "L2", "L3")) == {"L1", "L2", "L3"}   # 준 레인은 그대로
        assert kinds(5, sensor=False) == set()                            # 센서를 안 쓰면 비운다
    finally:
        DE.set_profile(2)
