"""2차 촬영(두 각도 38쌍) 평가 — 카메라 2대 파이프라인 (docs/multiview-design.md §6 1-2~1-6).

    python scripts/dual_eval.py run        # 짝마다 두 카메라를 돌려 기록 (시차 0 으로 — 시차는 judge 에서 반영)
    python scripts/dual_eval.py sync       # 두 화면의 손님 위치 변화로 짝마다 시차 추정 → labels/store01_dual/sync.csv
    python scripts/dual_eval.py calibrate  # 정상(N) 영상으로 선반 카메라 x → 선반 앞 띠 위치 변환을 맞춤 → angle0.yaml
    python scripts/dual_eval.py judge      # 저장된 기록으로 합치기·판정만 다시 (몇 초)
    python scripts/dual_eval.py --shoot 3 run|calibrate|judge   # 3차 촬영 (source/2(angle*), 영상별 구역·실제 장면 시각 — scripts/shoot3_eval.py)
    python scripts/dual_eval.py --shoot 4 run|calibrate|judge   # 4차 촬영 (source/3(angle*), 3차와 같은 방식 — 회차별 경로는 scripts/shoots.py)
        --only "N*,T1"   짝 이름 패턴     --detail-off  선반 카메라 없이 (전체 카메라만, 1-2 기준선)
        --sensor          가짜 센서 기록(labels/store01_dual/fake_sensor/<짝>.csv)을 함께 (1-6)
        --payments        계산대 체류 대신 결제 라벨(<라벨 폴더>/payments.csv)을 결제 기록으로 (E-13).
                          3차는 바코드 삑 소리 초안(scripts/labeling/beep_payments.py)을 label_payments.py --shoot 3 으로 확인한 것

기준값은 정상(N) 영상으로 정하고 고정한 뒤 절도(T)·복합(C)으로 채점한다 (1차 촬영과 같은 방식).
영상은 저장소 밖 ../../source/1(angle0)·1(angle1).

채점 (2026-11-10, limitations A-15): 정답은 정답표(labels/store01_dual/truth.csv)의 expected 를 읽는다 — 짝 이름 첫 글자가 아니다
(C2 는 복합 세트지만 미결제 이탈). 판정이 하나도 안 나온 짝은 '판정 없음'으로 따로 센다. 정상 짝은 HIGH_RISK 가 없으면 맞음이라
판정 없음도 맞음에 들어가는데, 그 수를 함께 찍어 CLEAR 까지 간 것과 구분한다. 손님이 돌아와 판정이 바뀐 경우(E-15)를 보려고
'손님별 마지막 판정' 기준 점수도 함께 낸다.
"""

from __future__ import annotations

import argparse
import csv
import fnmatch
import json
import shutil
import sys
from copy import deepcopy
from pathlib import Path

import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from src.core.config import AppConfig, CameraConfig, InteractionConfig, apply_judge_overrides  # noqa: E402
from src.core.types import Frame, RiskLevel, TakeCandidate  # noqa: E402
from src.fusion.judge import DualJudge  # noqa: E402
from src.fusion.shelf_events import TimeAxis, load_sensor_events  # noqa: E402
from src.inputs.sync import SyncRow, SyncTable, best_lag  # noqa: E402
from src.risk.customers import ShelfVisit  # noqa: E402
from src.risk.engine import RiskEngine  # noqa: E402
from src.risk.payments import PaymentFeed  # noqa: E402
from src.sinks.observation_log import read_identities  # noqa: E402
from src.zones.floor import FloorMap, FloorZoneMap, detail_floor_map, shelf_image_zones  # noqa: E402
import shoots  # noqa: E402
import sync_pair  # noqa: E402

OUT = ROOT / "outputs" / "dual_eval_pose3"
"""기본 기록 — 전체 카메라 관절 모델 + 발목 발 점 + 사용자 구역(2026-11-09 채택). 그 전 기본은 dual_eval_edgegap (기존 탐지 모델·상자 발 점)."""
ZONES = ROOT / "zones" / "store01_dual"
LABELS = ROOT / "labels" / "store01_dual"
STRIDE = {"angle1": 4, "angle0": 2}
RECORDS = {2: "dual_eval_pose3", 3: "dual_eval_shoot3_prod", 4: "dual_eval_shoot4", 5: "dual_eval_shoot5"}
"""회차의 기본 실행 기록 (outputs/ 아래) — 회귀 검사 기준 · 분석 도구의 회차 보기가 이것을 읽는다.
3차는 **상품 모델 기록**이다 (후속 56, 2026-11-20 사용자 결정): 최종 판정은 상품 모델 기록 + 센서 로그 + 결제 로그로 낸다.
일반 탐지 모델로 만든 예전 기준 기록은 outputs/dual_eval_shoot3 (상품 모델 기록을 만드는 재료로 남아 있다)."""
PRODUCT_MODEL = "training/products/handoff/products-model-v2/yolov8n_1280_v2.pt"
"""3차 상품 탐지 모델 (2차 yolov8n, 3종). 저장소에 없다 (handoff/ 는 올리지 않는다) — 기록을 새로 만들 때만 필요하고 판정(judge)에는 필요 없다."""
JUDGE_FILES = {2: "store01_dual_judge.yaml", 3: "store01_shoot3_judge.yaml", 4: "store01_shoot4_judge.yaml",
               5: "store01_shoot5_judge.yaml"}
JUDGE_FILE: Path | None = ROOT / "configs" / JUDGE_FILES[2]
"""분석 도구의 '수치 조정'에서 적용한 판정 값 (절.키: 값). 없으면 코드의 기본 그대로. None 이면 읽지 않는다.
촬영 회차마다 파일이 다르다 (set_profile)."""
OVERRIDES: list[str] = []
OVERVIEW_IDENTITY: dict = {}
"""전체 카메라의 신원 계층만 바꿀 값 (IdentityConfig 칸 이름 → 값). `--set identity.*` 는 두 카메라 모두에 들어가므로,
전체 카메라에만 시험할 때 쓴다 (scripts/diagnose/identity_hold.py)."""
OVERVIEW_POSE = False
OVERVIEW_DETECTOR = "yolo-pose"   # 발목 발 점에 관절이 필요 (2026-11-09 채택). 그 전 기본은 "yolo"
SHOOT = 2
"""촬영 회차. 3 이상이면 set_profile 이 경로를 바꾸고, 영상별 구역·실제 장면 시각·카메라 움직임을 되돌린 선반 카메라 위치를 쓴다.
4차(2026-11-19)는 3차와 같은 방식이다 — 코드의 'SHOOT >= 3' 갈래를 함께 탄다."""
_PAIR_ZONES: dict[str, Path] = {}
PAIR_ERRORS = (KeyError, ValueError, FileNotFoundError)
"""3차에서 한 짝만 실패로 기록하고 넘어갈 오류 (카메라 맞추기 없음·장면 수 불일치·파일 없음). 2차는 그대로 멈춘다."""
SENSOR_LANES: tuple[str, ...] | None = None
"""--sensor 에서 쓸 레인 (None = 그 회차의 shoots.Shoot.sensor_lanes — 4차 L1,L2 · 5차 L1~L3). --sensor-lanes L1,L2"""
SENSOR_LAG_S = 3.0
"""4차 --sensor: 센서 기록이 꺼냄보다 늦게 오는 시간 (fusion.sensor_lag_seconds). 정상(N) 영상에서 쟀다 — 그 종류를 꺼낸 선반 방문이
끝난 뒤에 온 센서 기록의 가장 큰 늦음이 4차 2.1초(N04). 센서 시각이 초 단위라 1초를 더해 3초.
(고를 때는 3차 센서 기록도 함께 봤다 — 3차 1.8초(N11). 센서 로그는 4차에만 해당해 3차는 이제 센서로 판정하지 않는다, 후속 84.)"""
TENTATIVE = 0.0   # 전체 카메라 임시 신원 시간 (identity.tentative_seconds, C-11) — 0 이면 끔
"""전체 카메라 팔 뻗기를 판정에 넣음 (--overview-pose). 관절 모델 자체는 OVERVIEW_DETECTOR 가 정한다."""
EDGE_SIDES = {"angle1": ["left", "right", "bottom"], "angle0": ["left", "top", "right"]}
"""가장자리 규칙을 적용할 변 — 화각 때문에 늘 잘리는 변(전체 카메라 위쪽 머리, 선반 카메라 아래쪽 발)은 뺀다 (C-18)."""
"""60FPS 전체 카메라는 4장에 1장, 30FPS 선반 카메라는 2장에 1장 — 둘 다 초당 15장."""


def set_profile(shoot: int) -> None:
    """촬영 회차별 경로. 2 는 지금까지 그대로."""
    global SHOOT, OUT, ZONES, LABELS, JUDGE_FILE
    SHOOT = shoot
    _PAIR_ZONES.clear()
    if shoot >= 3:
        import shoot3_eval
        import shoots

        OUT = ROOT / "outputs" / RECORDS[shoot]
        ZONES, LABELS = shoots.get(shoot).zones, shoots.get(shoot).labels
        shoot3_eval.set_shoot(shoot)   # 카메라 맞추기 표(register.csv)도 그 회차 것으로
    else:
        OUT = ROOT / "outputs" / RECORDS[2]
        ZONES = ROOT / "zones" / "store01_dual"
        LABELS = ROOT / "labels" / "store01_dual"
    # 수치 조정에서 적용한 값은 그 촬영의 카메라 자리에 맞춘 것 — 회차마다 따로 둔다 (2026-11-13)
    JUDGE_FILE = ROOT / "configs" / JUDGE_FILES[shoot if shoot >= 3 else 2]


BASE_PAIR = "_base"
"""영상이 아니라 '구역을 그린 기준 화면 자리 그대로'를 뜻하는 이름 (실시간 카메라, scripts/live_run.py — 후속 87)."""


LIVE_H: tuple | None = None
"""실시간 카메라의 자리 (전체 카메라, 선반 카메라) 호모그래피: 영상 픽셀 → 기준 화면 픽셀. BASE_PAIR 의 구역을 이만큼 옮긴다.
None 이면 구역을 그린 자리 그대로. set_live_alignment 로 정한다 (scripts/live_align.py 가 첫 장면으로 맞춘 값, 후속 88)."""


LIVE_POINT_H0 = None
"""실시간 선반 카메라의 사람 위치(바닥 위의 점)를 **그 회차의 기준 화면**으로 옮기는 호모그래피 (영상 픽셀 → 회차 기준 화면 픽셀).
그날의 기준(scripts/live_setup.py, 후속 90)으로 돌릴 때만 준다 — 구역은 그날의 기준 화면에 그려져 있지만 band_map 은 회차의
기준 화면 좌표로 맞춘 값이라, 사람 위치는 두 단계(영상 → 그날 기준 → 회차 기준)를 거친다. None 이면 LIVE_H 의 선반 카메라 값."""


def set_live_alignment(h1=None, h0=None, point_h0=None) -> None:
    """실시간 카메라의 자리를 정한다 (둘 다 None 이면 그린 자리 그대로). BASE_PAIR 의 구역을 다음에 새로 만든다."""
    global LIVE_H, LIVE_POINT_H0
    LIVE_H = None if h1 is None and h0 is None else (h1, h0)
    LIVE_POINT_H0 = point_h0
    _PAIR_ZONES.pop(BASE_PAIR, None)


def _live_h() -> tuple:
    import numpy as np
    return LIVE_H if LIVE_H is not None else (np.eye(3), np.eye(3))


def zones_dir(pair: str) -> Path:
    """그 짝이 쓸 구역 폴더. 3차는 기본 구역을 그 영상의 카메라 위치로 옮긴 파일을 (한 번 실행에 한 번) 새로 만든다.
    BASE_PAIR (실시간 카메라) 는 LIVE_H 만큼 옮긴 구역."""
    if SHOOT < 3:
        return ZONES
    if pair not in _PAIR_ZONES:
        import shoot3_eval
        _PAIR_ZONES[pair] = shoot3_eval.make_pair_zones(pair, OUT / "zones", ZONES,
                                                        hs=_live_h() if pair == BASE_PAIR else None)
    return _PAIR_ZONES[pair]


def detail_point_for(pair: str):
    """3차: 선반 카메라 사람 위치를 area_setting 좌표로 (band_map 입력). 2차: None (상자 가운데 x 그대로)."""
    if SHOOT < 3:
        return None
    import shoot3_eval
    if pair == BASE_PAIR:
        return shoot3_eval.detail_point(LIVE_POINT_H0 if LIVE_POINT_H0 is not None else _live_h()[1])
    return shoot3_eval.detail_point(shoot3_eval.homographies("angle0")[pair])


def kind(pair: str) -> str:
    return {"N": "정상", "T": "절도", "C": "복합 정상"}.get(pair[0], "기타")   # 4차의 L1 · S1 은 '기타'


# ---------------------------------------------------------------------- 채점

def load_truth(path: Path | None = None) -> dict[str, dict]:
    """정답표: 짝 → {"expected": "HIGH_RISK" | "CLEAR", "people": 손님 수, "set": normal | theft | complex}."""
    path = path or LABELS / "truth.csv"
    if not path.exists():
        return {}
    with open(path, encoding="utf-8", newline="") as f:
        return {r["pair"]: {"expected": r["expected"].strip(), "people": int(r["people"]), "set": r["set"].strip()}
                for r in csv.DictReader(f)}


def score(pair: str, finals: list[tuple[int, str]], people: int, truth: dict | None) -> dict:
    """한 짝 채점. finals = 시간 순서의 (손님 번호, 최종 판정) — WARNING 은 뺀 것.

    - expected: 정답표의 expected. 정답표에 없는 짝만 이름 첫 글자(T = 절도)로 대신하고 expected_source="name" 으로 남긴다.
    - correct: HIGH_RISK 가 한 번이라도 났는지가 정답과 같은가 (경보는 울리면 되돌릴 수 없다 — E-2).
    - no_verdict: 최종 판정이 하나도 없다. 정상 짝이면 correct 는 True 지만 CLEAR 까지 간 것이 아니다.
    - last_verdicts / correct_last: 손님별 마지막 판정만 본 것. 나갔다고 HIGH_RISK 를 낸 뒤 돌아와 결제하고
      CLEAR 로 나간 손님(E-15)은 여기서 경보가 아니다.
    - verdict_owners: 시간 순서의 [손님 번호, 판정] 전부 — 중간에 울린 경보가 누구 것인지까지 (회귀 검사 --strict 가 견준다).
    - outcome: hit(절도 잡음) / miss(절도 놓침) / false_alarm(거짓 경보) / pass(정상 통과) / no_verdict(정상인데 판정 없음).
    """
    row = (truth or {}).get(pair)
    if row is None:
        expected, source = ("HIGH_RISK" if pair[0] == "T" else "CLEAR"), "name"
    else:
        expected, source = row["expected"], "truth"
    theft = expected == "HIGH_RISK"
    levels = [level for _, level in finals]
    last: dict[int, str] = {}
    for pid, level in finals:
        last[pid] = level
    alarm, alarm_last = "HIGH_RISK" in levels, "HIGH_RISK" in last.values()
    no_verdict = not levels
    if theft:
        outcome = "hit" if alarm else "miss"
    else:
        outcome = "false_alarm" if alarm else ("no_verdict" if no_verdict else "pass")
    people_expected = row["people"] if row else None
    return {
        "expected": expected, "expected_source": source, "outcome": outcome,
        "correct": alarm == theft, "correct_last": alarm_last == theft, "no_verdict": no_verdict,
        "last_verdicts": {str(pid): level for pid, level in last.items()},
        "verdict_owners": [[str(pid), level] for pid, level in finals],
        "people_expected": people_expected,
        "people_ok": None if people_expected is None else people == people_expected,
    }


def summarize(rows: list[dict]) -> dict:
    """짝별 채점(rows)을 세트별·전체로 모은다. 찍는 것은 print_summary."""
    def part(sel: list[dict]) -> dict:
        right = [r for r in sel if r["correct"]]
        return {
            "n": len(sel), "correct": len(right),
            "correct_decided": sum(not r["no_verdict"] for r in right),
            "correct_no_verdict": sum(r["no_verdict"] for r in right),
            "no_verdict": sum(r["no_verdict"] for r in sel),
            "correct_last": sum(r["correct_last"] for r in sel),
            "wrong": [r["pair"] for r in sel if not r["correct"]],
        }
    # 정답표에도 없고 이름으로도 종류를 모르는 짝(4차 L1 등)은 채점하지 않는다 — 정상으로 치면 점수가 틀린다
    unscored = [r["pair"] for r in rows if r["kind"] == "기타" and r["expected_source"] == "name"]
    rows = [r for r in rows if r["pair"] not in unscored]
    out = {k: part([r for r in rows if r["kind"] == k]) for k in ("정상", "절도", "복합 정상")}
    out["전체"] = part(rows)
    out["unscored"] = unscored
    counted = [r for r in rows if r.get("people_ok") is not None]
    out["people"] = {"n": len(counted), "ok": sum(r["people_ok"] for r in counted),
                     "wrong": [r["pair"] for r in counted if not r["people_ok"]]}
    out["by_name"] = [r["pair"] for r in rows if r["expected_source"] == "name"]
    return out


def print_summary(summary: dict, label: str = "") -> None:
    head = f"[{label.strip()}] " if label.strip() else ""
    for k in ("정상", "절도", "복합 정상", "전체"):
        s = summary[k]
        if not s["n"]:
            continue
        note = f" (그중 판정 없이 맞음으로 센 짝 {s['correct_no_verdict']})" if s["correct_no_verdict"] else ""
        print(f"{head}{k}: {s['correct']}/{s['n']} 맞음{note}")
    s = summary["전체"]
    if s["n"]:
        print(f"{head}  판정이 나와서 맞음 {s['correct_decided']} · 판정 없이 맞음 {s['correct_no_verdict']} · "
              f"틀림 {s['n'] - s['correct']} ({', '.join(s['wrong']) or '-'}) · 판정 없는 짝 {s['no_verdict']}")
        print(f"{head}  손님별 마지막 판정 기준(돌아와 판정이 바뀐 경우 반영): {s['correct_last']}/{s['n']}")
    p = summary["people"]
    if p["n"]:
        print(f"{head}  손님 수 맞은 짝: {p['ok']}/{p['n']}" + (f" (틀림 {', '.join(p['wrong'])})" if p["wrong"] else ""))
    if summary["by_name"]:
        print(f"{head}  정답표에 없어 이름 첫 글자로 채점한 짝: {', '.join(summary['by_name'])}")
    if summary.get("unscored"):
        print(f"{head}  정답을 몰라 채점에서 뺀 짝: {', '.join(summary['unscored'])}")


def pairs(pattern: str | None) -> list[str]:
    names = sync_pair.all_pairs(SHOOT)
    if not pattern:
        return names
    pats = [p.strip() for p in pattern.split(",")]
    return [n for n in names if any(fnmatch.fnmatch(n, p) for p in pats)]


_UNSET = object()


def use_product_records(cfg: AppConfig) -> None:
    """3차 기본: 상품 모델 기록으로 판정한다 (후속 56). 까닭은 dual_config 의 3차 갈래 설명."""
    cfg.shelves.model_path = PRODUCT_MODEL
    cfg.fusion.overview_count = cfg.fusion.overview_owner = True
    cfg.fusion.hold_per_run = True   # 든 구간마다 따진다 — 선반 밖에서 시작한 든 구간은 버린다 (후속 72)
    cfg.fusion.item_tracks = True   # 손에 든 것을 물건 단위로 센다 — 선반에서 나온 상자만 상품이다 (후속 73). 켜면 위 hold_per_run 대신 이것
    cfg.fusion.item_tracks_detail = True   # 선반 카메라의 상품 상자도 같은 기준으로 따라가 같은 장부에 넣는다 (후속 74).
    # 선반 카메라의 모든 장면 상품 기록 (product_overview_items.py --camera angle0) 이 없는 짝은 전체 카메라만으로 센다 (judge 가 알림)
    cfg.fusion.overview_instant = True   # 손에 든 것을 보면 바로 센다 (후속 59) — 방문이 끝나면 그 개수 · 주인으로 바뀐다
    cfg.fusion.holder_over_owner = True   # 주인을 정한 방문도 다른 손님이 먼저 든 상품은 그 손님에게 나눈다 (후속 71, 4차 C12)
    cfg.fusion.handover = True   # 손님끼리 건넨 것을 장부에 넣는다 (후속 70) — 든 손님이 경보, 건넨 손님은 확인 필요


def live_inputs(cfg: AppConfig, sensor: bool, payments: bool, lanes: tuple[str, ...] | None = None) -> tuple[str, ...] | None:
    """실시간 경로(live_sim · live_run)의 센서 · 결제 설정 — judge_pair 가 --sensor · --payments 로 하는 것과 같게 (후속 87).
    센서를 안 쓰는 레인의 종류는 카메라가 센다. 결제 기록이 들어오면 계산대 체류 규칙을 끄고, 3차부터는 남는 결제 나누기 · 모자란 결제 경보를 켠다.
    lanes 가 None 이면 judge_pair 처럼 그 회차의 믿는 레인 (shoots.Shoot.sensor_lanes) — 못 믿는 레인까지 넣으면 fusion.sensor_other_agree 가
    그 레인의 '기록 없음'을 '꺼냄 없음'으로 읽는다 (후속 89).
    **쓴 레인을 돌려준다 — 센서 입력(LiveSensorFeed)에도 이 값을 넘겨야 한다.** 판정 설정에서 뺀 레인의 기록이 입력으로 들어오면
    그 종류는 카메라 개수에 센서 개수가 더해져 두 번 세어진다 (Codex 코드 리뷰 R1)."""
    if lanes is None and SHOOT in shoots.SHOOTS:
        lanes = shoots.get(SHOOT).sensor_lanes
    cfg.fusion.sensor_kinds = {lane: k for lane, k in cfg.fusion.sensor_kinds.items()
                               if sensor and (lanes is None or lane in lanes)}
    if payments:
        cfg.risk.payment_mode = "feed"
        if SHOOT >= 3:
            for key in ("share_surplus_payments", "partial_payment_alert"):
                if not any(o.split("=")[0].strip() == f"risk.{key}" for o in OVERRIDES):
                    setattr(cfg.risk, key, True)
    return lanes


def missing_model(cfg: AppConfig) -> Path | None:
    """선반 물건 탐지 모델 파일이 없으면 그 경로 (있으면 None). 상대 경로는 experiments/tracking 기준."""
    model = Path(cfg.shelves.model_path)
    return None if (model if model.is_absolute() else ROOT / model).exists() else model


def copy_overview_products(source: Path, out: Path) -> list[str]:
    """전체 카메라 상품 기록(<짝>/angle1/product_items.*)을 다른 실행 폴더의 같은 짝으로 가져온다. 가져온 파일 이름들.
    영상과 상품 모델에만 달린 기록이라(신원 · 구역 설정과 무관) 저장분으로 다시 계산할 때 그대로 쓴다.
    선반 카메라의 모든 장면 상품 기록(<짝>/angle0/product_items.*, fusion.item_tracks_detail)도 있으면 같이 가져온다."""
    done = []
    for camera in ("angle1", "angle0"):
        for name in OVERVIEW_PRODUCT_FILES:
            src = source / camera / name
            if src.exists():
                (out / camera).mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, out / camera / name)
                if camera == "angle1":
                    done.append(name)
    return done


def dual_config(base: AppConfig, pair: str, offset_ms: float = 0.0, judge_file=_UNSET, overrides=_UNSET) -> AppConfig:
    """judge_file·overrides 를 안 주면 모듈 값(JUDGE_FILE·OVERRIDES)을 쓴다. 주면 그 값으로만 — 모듈 값을 건드리지 않고
    '적용한 값 없이'·'--set 없이' 설정을 보고 싶을 때 (분석 도구의 수치 조정)."""
    judge_file = JUDGE_FILE if judge_file is _UNSET else judge_file
    overrides = OVERRIDES if overrides is _UNSET else overrides
    cfg = deepcopy(base)
    # 끊겼다 되살아난 추적 번호는 다시 판정 (C-22) — 가장자리 변과 함께 켜면 손님 수 36→38/38, 판정 변화 없음
    # (2026-11-04 3차 비교). --set identity.track_gap_recheck_seconds=0 으로 끌 수 있다.
    cfg.identity.track_gap_recheck_seconds = 1.0
    # 바닥 구역 판단의 발 점 = 발목 (B-15, 2026-11-09 채택) — 사용자가 실제 바닥 자리에 맞춰 그린 구역과 짝.
    # 관절이 없는 예전 기록은 상자 아래 가운데로 대신한다. --set zones.foot_point=bbox 로 예전 방식.
    cfg.zones.foot_point = "ankle"
    # 직전 짝 가산점은 바로 앞 조각의 짝에게만 (후속 44, 2026-11-14) — 선반 카메라에서 몇 초 사라졌다 돌아온 번호가
    # 사라지기 전의 짝을 붙들던 것. 3차 C15 1조각이 고쳐지고 2차 38쌍은 달라지는 조각 0.
    cfg.fusion.keep_bonus_recent_only = True
    # 3차: 선반 카메라에도 바닥 지도가 있다 → 두 화면 짝을 바닥 위 거리로 (후속 39, 2026-11-13).
    # 39쌍에서 끊김 23 → 2번, 다른 사람과 맺힘은 그대로. --set fusion.position_mode=band 로 예전 방식(띠 한 줄).
    # 3차: 매장 안 바닥을 밟은 근거가 있는 신원만 짝 후보 (후속 43, 2026-11-13) — 창가 겉옷·가방의 가짜 사람 상자가 손님의 짝을
    # 가로채던 3조각이 0 으로, 짝 바뀜 13 → 7번, 판정은 그대로. --set fusion.link_customers_only=false 로 끈다.
    # 2차에서는 안 켠다: 띠 위치로 잇는 2차는 막 들어온 손님의 짝 6조각을 잃었다 (판정은 그대로 31/38).
    # 3차: 이미 신원이 있는 상자와 포개진 상자에는 새 신원을 만들지 않고 보류하되, 두 상자의 관절이 멀면(다른 사람) 보류하지 않는다
    # (후속 45·46, 2026-11-14). 한 사람이 가려지며 상자가 둘로 나오는 3차 자리에서 손님 수 38 → 39/39(C03), 손님 아닌 번호와 맺힌 짝 3 → 0,
    # 판정 점수 그대로. 관절 기준 0.5 는 정상 영상에서 고름(같은 사람 0.17 이하 · 다른 상자 0.91 이상).
    # 2차에서는 안 켠다: 해는 없지만(관절을 보면 C15 가 안 틀려진다) 이득도 없다. --set identity.nested_hold_overlap=0 으로 끈다.
    if SHOOT >= 3:
        cfg.fusion.position_mode = "floor"
        cfg.fusion.link_customers_only = True
        cfg.identity.nested_hold_overlap, cfg.identity.nested_pose_gap = 0.7, 0.5
        # 3차: 기준은 상품 모델 기록이다 (후속 56, 2026-11-20 사용자 결정 — 최종 판정은 상품 모델 기록 + 센서 로그 + 결제 로그).
        #  - 선반 물건 탐지 = 상품 모델. 일반 탐지 모델은 이 상품들을 못 봐 선반 지도가 대부분 '변화 없음'이었다 (개수 맞은 영상 7 → 34 / 39, 후속 50).
        #  - 선반 방문의 개수 = 전체 카메라가 센 상품 개수 (후속 54), 주인을 못 정한 방문의 주인 = 그 상품을 먼저 든 사람 (후속 55).
        # 전체 카메라의 '선반 앞 머묾'은 2차 · 3차 모두 판정에 없다 (후속 58 — 상품 · 관절 인식 전의 임시 근거라 코드를 지웠다).
        # 2차에는 상품용 모델이 없어 개수 · 든 사람을 못 켠다 — 그래서 2차 T9 를 놓친다 (32 → 31, 한계 D-1).
        use_product_records(cfg)
        # 센서를 쓰는 판정(--sensor)은 종류별로 합친다 (후속 61, D-24): 센서 레인의 종류는 센서 개수만, 센서 없는 종류(애플사이다)는 카메라 개수.
        # 쓰는 레인만 남기는 것은 judge_pair 가 한다 (--sensor 가 없으면 비운다). 센서는 꺼낸 뒤 늦게 적는다 — 늦음은 정상(N) 영상에서 쟀다.
        cfg.fusion.sensor_kinds = dict(shoots.LANE_KIND)
        # max 규칙의 예외 둘 (후속 89, 5차): 센서가 기록한 방문에서 개수 쓰는 카메라가 센서보다 더 본 것을 다른 카메라와 맞춰 본다.
        #  - sensor_other_agree: 센서와 다른 카메라가 종류마다 같은 순변화면 더 본 것을 안 셈 (4차 1 N04 · 5차 12 방문)
        #  - sensor_kind_swap: 센서가 B 를, 카메라가 A 를 더 봤고 다른 카메라는 A 를 안 봤으면 같은 물건 (4차 0 · 5차 3 방문)
        # 센서 기록이 없으면(놓침일 수 있음 — 4차 S1) 예전 max 그대로. --set fusion.sensor_other_agree=false 등으로 끈다.
        cfg.fusion.sensor_other_agree = True
        cfg.fusion.sensor_kind_swap = True
        # 센서 기록이 온 순간 그 개수를 장부에 먼저 넣는다 (후속 95) — 선반 방문이 끝나면 방문의 개수 · 주인으로 바뀐다.
        # 센서를 안 쓰는 판정(--sensor 없음)은 sensor_kinds 가 비어 아무것도 안 한다.
        cfg.fusion.sensor_instant = True
        # 센서 레인에 그 레인의 상품이 아닌 것이 놓이면 그 놓음의 종류는 카메라로, 손님은 확인 필요 (후속 96)
        cfg.fusion.lane_kind_check = True
        cfg.fusion.shelf_kind_check = True     # 선반 물품 종류 검사 (후속 97) — 선반 카메라의 모든 장면 상품 기록이 있는 짝에서만 돈다
        cfg.fusion.count_source = shoots.get(SHOOT).count_source   # 개수를 어느 카메라에서 — 카메라 자리마다 다르다 (3차 전체 카메라, 4차 선반 지도)
        cfg.fusion.sensor_lag_seconds = SENSOR_LAG_S
        cfg.fusion.slot_evidence = False   # 상품 모델이 진열 상품을 다 안다 — 칸 그림 비교는 방문에 안 붙인다 (후속 61, 4차 C16)
        cfg.shelves.top_merge = shoots.get(SHOOT).top_merge   # 선반 지도의 상자 묶기 — 카메라 자리마다 (4차만 켬, run · replay 에만 듣는다)
    # 한 장면에 같은 신원은 상자 하나만 — 둘이 겹치면 그 신원의 평균 외형과 더 닮은 상자가 지키고 나머지는 다시 판정 (후속 48, 2026-11-16).
    # 3차 T09: 창가 그림 상자의 신원을 문 앞 손님이 받아 가 창가 상자가 손님으로 그려지던 것 — 0.27초 뒤 창가 상자가 신원을 되찾고 손님은 새 신원.
    # 같은 신원 두 상자 장면 3차 92 → 0 · 2차 1 → 0, 판정 점수·손님 수 그대로. 기준값 없는 규칙. --set identity.one_box_per_identity=false 로 끈다.
    cfg.identity.one_box_per_identity = True
    # 전체 카메라가 두 사람의 번호를 뒤바꿔 붙인 것을 선반 카메라로 알아채 되돌린다 (후속 49, 2026-11-16, C-26).
    # 선반 카메라 두 사람의 짝이 서로 맞바뀌고 · 그 무렵 전체 카메라 두 상자는 겹쳤고 · 선반 카메라 두 상자는 떨어져 있었을 때만.
    # 3차 39쌍·2차 38쌍에서 걸린 곳은 3차 C20 16.1초 한 곳. --set fusion.swap_repair=false 로 끈다.
    cfg.fusion.swap_repair = True
    # 맞바뀜을 되돌릴 때 전체 카메라가 본 것은 '헷갈리기 시작한 구간에서 번호가 바뀐 때'부터 바꿔 읽고, 헷갈린 장면의 '든 사람'은
    # 적지 않는다 (후속 68, 4차 C05). 판정 점수 2 · 3 · 4차 그대로. --set fusion.swap_since_confusion=false 로 끈다.
    cfg.fusion.swap_since_confusion = True
    # 전체 카메라에서 합쳐졌던 사람의 상자가 다시 생긴 순간, 선반 카메라의 앞뒤 순서로 번호가 바뀌었는지 바로 묻는다 (후속 69, 2단계).
    # 선반 카메라 바닥 지도가 있는 3 · 4차에서만 일한다. 걸린 곳: 4차 C05 8.87초, C06 7.20 · 7.93초. --set fusion.swap_ask_detail=false 로 끈다.
    cfg.fusion.swap_ask_detail = True
    _apply_set(cfg, overrides, early=True)   # 아래에서 이 값을 베껴 쓰는 설정(선반 카메라 손 뻗기 등)에도 반영되게 먼저 한 번
    video, ref = sync_pair.pair_files(pair, SHOOT)
    zdir = zones_dir(pair)
    cfg.cameras = [
        CameraConfig("angle1", str(ref), "overview", str(zdir / "floor.yaml"), 0.0, STRIDE["angle1"],
                     OVERVIEW_DETECTOR,
                     {"edge_sides": EDGE_SIDES["angle1"], "tentative_seconds": TENTATIVE, **OVERVIEW_IDENTITY}),
        CameraConfig("angle0", str(video), "detail", str(zdir / "angle0.yaml"), offset_ms, STRIDE["angle0"], "yolo-pose",
                     {"edge_sides": EDGE_SIDES["angle0"]}),
    ]
    # 선반 카메라 손 뻗기 = 손목이 칸(SHELF 구역) 안에 0.3초 이상 (설계 M-6). 기준값은 N 으로 다시 본다.
    cfg.detail_interaction = InteractionConfig(**{**cfg.interaction.__dict__, "signal": "hand",
                                                  "min_seconds": 0.3, "hand_conf": 0.3})
    cfg.risk.payment_mode = "dwell"   # 결제 기록 없음: 계산대 체류 = 결제 (사용자 확인 규칙)
    # 매장 안 바닥(선반 앞·계산대·통로)에 1초 이상 들어온 사람만 손님 — 문 앞·창밖 행인·입장 순간 겹친 상자 제외 (C-20)
    cfg.risk.inside_zones, cfg.risk.inside_seconds = ["shelf", "counter", "aisle"], 1.0
    # 문 구역 안이면 통로와 겹쳐도 매장 안이 아님 — 3차 통로가 문을 덮어 입구에 서 있던 사람이 손님이 됐다 (후속 29, 2차 그대로)
    cfg.risk.inside_excludes_exit = True
    # 출구 쪽에서 사라졌다 다시 나타난 사람: 옛 신원과 1초 미만 '함께 보인' 것은 봐주고 기준 0.8 로 나중에 합친다
    # (3차 C14 손님 수 고침, 2차 신원 변화 0 — 후속 31)
    cfg.identity.late_merge_overlap_seconds, cfg.identity.late_merge_threshold = 1.0, 0.8
    # 영상 끝에 출구 구역 안이면 나가는 중 — 화면 끝 조건을 끔 (2·3차 모두, 후속 23·25).
    # 3차는 출구가 화면 가운데, 2차는 출구(오른쪽 위)에서 상자가 위쪽 끝에만 걸려 '왼쪽·오른쪽 끝' 조건을 못 넘었다.
    cfg.risk.exit_end_at_edge_only = False
    # 나감 HIGH_RISK 를 5초 보류 — 그 안에 돌아오면 버림 (3차 C12·C15, 2차 C12: 나갔다 곧 돌아와 결제). 3·5·8초 모두 같은 결과, 3차 C12 복귀가 2.7초 뒤라 여유를 둠 (후속 33)
    cfg.risk.exit_hold_seconds = 5.0
    # 나간 손님이 다시 보여도 그 상자가 다른 손님의 상자를 80% 넘게 덮으면 돌아온 게 아니다 — 겹쳐 생긴 상자 2장에 번호가 잘못 붙어
    # 나감 판정이 지워졌다 (4차 L1 은 100% 덮음, 후속 61). 정상 영상에서 고른 값이 아니다 — 한 사람에게 상자가 둘 생겼다는 구조로 정했다.
    cfg.risk.return_cover_ignore = 0.8
    if OVERVIEW_POSE:
        cfg.fusion.overview_reach_seconds = 0.3   # 선반 카메라 손-칸 접촉과 같은 기준에서 시작 (N 으로 다시 본다)
    cfg.output.write_video = False
    cfg.shelves.log_items = True
    from fake_sensor import UNIT_G
    cfg.fusion.sensor_unit_g = dict(UNIT_G)
    # 여기까지가 코드의 기본. 그 위에 적용한 판정 값(수치 조정), 그 위에 이번 실행만의 --set 을 얹는다.
    # (2026-11-10 까지는 --set 을 위에서 먼저 얹어, risk.inside_seconds·payment_mode 는 바로 아래 기본값에 덮여 무시됐다.)
    apply_judge_overrides(cfg, judge_file)
    _apply_set(cfg, overrides)
    return cfg


def _apply_set(cfg: AppConfig, overrides: list[str], early: bool = False) -> None:
    """early: dual_config 앞쪽의 첫 적용 — 아직 만들어지지 않은 절(detail_interaction)은 건너뛴다 (끝에서 다시 적용된다)."""
    for item in overrides:
        key, value = item.split("=", 1)
        section, name = key.split(".")
        target = getattr(cfg, section)
        if target is None and early:
            continue
        setattr(target, name, yaml.safe_load(value))


# ---------------------------------------------------------------------- run

def cache_fingerprints(cfg: AppConfig) -> dict[str, dict]:
    """카메라별 저장분 유효 조건 (src/replay/cache.py fingerprint) — 사람 아님 영역·선반 영역·칸 좌표는 구역 파일에서."""
    from src.replay.cache import fingerprint

    out = {}
    for cam in cfg.cameras:
        raw = yaml.safe_load(Path(cam.zones).read_text(encoding="utf-8")) or {}
        if cam.role == "overview":
            out[cam.name] = fingerprint(cfg, cam, ignore_image=raw.get("ignore_image") or [])
        else:
            out[cam.name] = fingerprint(cfg, cam, shelf_areas=raw.get("shelves") or [],
                                        slots=[[z.get("name"), z.get("polygon")] for z in raw.get("zones") or []])
    return out


OBSERVATION_FILES = ("identities.jsonl", "take_candidates.jsonl", "identity_merges.jsonl", "shelf_visits.jsonl",
                     "slot_changes.jsonl", "shelf_items.jsonl", "consistency.jsonl")
"""카메라 폴더에 관찰 층이 쓰는 기록 — replay 가 시작 전에 지운다(이전 실행 것이 남아 섞이지 않게)."""
OVERVIEW_PRODUCT_FILES = ("product_items.jsonl", "product_items.meta.json")
"""전체 카메라에서 찾은 상품 (scripts/products/product_overview_items.py 가 angle1 폴더에 쓴다). replay 는 저장분 폴더의 것을 그대로 가져온다."""


def run_pair(pair: str, base: AppConfig, out: Path, *, record: bool = False, replay_from: Path | None = None) -> str:
    """한 짝의 관찰 층을 돌려 out 에 기록한다. record: 저장분도 남김. replay_from: 그 폴더의 저장분으로 영상·모델 없이 다시 계산."""
    import cv2
    from src.identity.registry import IdentityRegistry
    from src.interaction.detector import InteractionDetector
    from src.multicam import build_multicam
    from src.replay import cache as rc
    from src.shelf.watcher import ShelfWatcher

    cfg = dual_config(base, pair)
    if replay_from is None:
        from src.detectors.yolo_detector import build_detector, build_item_detector
        from src.identity.embedder import build_embedder
        from src.trackers import build_tracker
    else:
        build_detector = build_tracker = build_embedder = lambda *a, **k: None   # 모델을 읽지 않는다
        build_item_detector = lambda *a, **k: None
        (out / ".done").unlink(missing_ok=True)
        for cam in cfg.cameras:
            for name in OBSERVATION_FILES:
                (out / cam.name / name).unlink(missing_ok=True)
    pipe = build_multicam(cfg, out, build_detector=build_detector, build_tracker=build_tracker,
                          build_embedder=build_embedder, build_item_detector=build_item_detector,
                          IdentityRegistry=IdentityRegistry, InteractionDetector=InteractionDetector,
                          ShelfWatcher=ShelfWatcher, RiskEngine=RiskEngine, PaymentFeed=PaymentFeed)
    caches = None
    if replay_from is not None:
        caches = {cam.name: rc.CameraCache.load(replay_from / pair / "cache" / f"{cam.name}.pkl.gz") for cam in cfg.cameras}
        rc.attach_replay(pipe, caches, cache_fingerprints(cfg))
    elif record:
        caches = rc.attach_recording(pipe, cache_fingerprints(cfg))
    stats = pipe.run()
    if replay_from is not None:
        src_meta = replay_from / pair / "meta.json"
        (out / "meta.json").write_text(src_meta.read_text(encoding="utf-8"), encoding="utf-8")
        for f in (replay_from / pair).glob("times_*.json"):
            (out / f.name).write_text(f.read_text(encoding="utf-8"), encoding="utf-8")
        copy_overview_products(replay_from / pair, out)   # fusion.overview_count (3차 기본) 가 읽는다
    else:
        meta = {}
        for cam in cfg.cameras:
            cap = cv2.VideoCapture(cam.source)
            meta[cam.name] = {"fps": cap.get(cv2.CAP_PROP_FPS), "frames": int(cap.get(cv2.CAP_PROP_FRAME_COUNT)),
                              "width": int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)),
                              "height": int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)), "stride": cam.stride}
            cap.release()
        (out / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
        if record:
            for name, cache in caches.items():
                cache.save(out / "cache" / f"{name}.pkl.gz")
    if pipe.detail is not None and pipe.detail.shelves is not None and pipe.detail.shelves.item_log:
        (out / "angle0" / "shelf_items.jsonl").write_text(
            "".join(json.dumps(r) + "\n" for r in pipe.detail.shelves.item_log), encoding="utf-8")
    (out / ".done").write_text("ok", encoding="utf-8")
    levels = [e.level.value for e in stats.events if e.level != RiskLevel.WARNING]
    total = sum(stats.frames.values())
    note = ""
    if replay_from is not None:
        spare = sum(c.spare_used for c in caches.values())
        note = f", 예비 외형 벡터 {spare}회" if spare else ""
    return f"완료 {total / max(stats.elapsed_sec, 1e-6):.1f} 장면/초, 판정 {levels}{note}"


LAST_RUN: dict = {"done": [], "failed": []}
"""마지막 run/replay 가 끝낸 짝과 실패한 짝 ({pair, error}) — scripts/regress.py 가 본다."""


def run(pattern: str | None, record: bool = False, replay_from: Path | None = None) -> None:
    from src.replay.cache import CacheMiss, FingerprintMismatch

    base = AppConfig.load(ROOT / "config.yaml")
    LAST_RUN["done"], LAST_RUN["failed"] = [], []
    names = pairs(pattern)
    if replay_from is None and names:
        model = missing_model(dual_config(base, names[0])) if SHOOT >= 3 else None
        if model is not None:
            raise SystemExit(f"선반 물건 탐지 모델이 없습니다: {model} — 3차 기록은 상품 모델로 만듭니다 (저장소에 없는 파일, "
                             "docs/shelf-map.md '3차 기준을 상품 모델 기록으로'). 다른 모델로 돌리려면 --set shelves.model_path=…")
    for pair in names:
        out = OUT / pair
        if replay_from is None and (out / ".done").exists():
            print(f"{pair}: 이미 있음 (건너뜀)", flush=True)
            continue
        try:
            message = run_pair(pair, base, out, record=record, replay_from=replay_from)
        except (CacheMiss, FingerprintMismatch) as e:
            LAST_RUN["failed"].append({"pair": pair, "error": f"{type(e).__name__}: {e}"})
            print(f"{pair}: 저장분으로 다시 계산 실패 — {e}", flush=True)
            continue
        except PAIR_ERRORS as e:
            if SHOOT < 3:
                raise
            LAST_RUN["failed"].append({"pair": pair, "error": f"{type(e).__name__}: {e}"})
            print(f"{pair}: 실패 {type(e).__name__}: {e} — 건너뜀", flush=True)
            continue
        LAST_RUN["done"].append(pair)
        print(f"{pair}: {message}", flush=True)


# ---------------------------------------------------------------------- 기록 읽기

class PairLog:
    def __init__(self, pair: str) -> None:
        d = OUT / pair
        self.pair = pair
        self.meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
        self.ids = {cam: self._by_frame(d / cam / "identities.jsonl") for cam in ("angle0", "angle1")}
        self.takes = {cam: self._takes(d / cam / "take_candidates.jsonl") for cam in ("angle0", "angle1")}
        self.merges = {cam: self._jsonl(d / cam / "identity_merges.jsonl") for cam in ("angle0", "angle1")}
        self.visits = self._jsonl(d / "angle0" / "shelf_visits.jsonl")
        self.slot_changes = self._jsonl(d / "angle0" / "slot_changes.jsonl")
        self.times: dict[str, list[float] | None] = {"angle0": None, "angle1": None}
        """3차: 카메라별 실제 장면 시각(ms). 2차: None (번호 ÷ fps)."""
        if SHOOT >= 3:
            import shoot3_eval
            video, ref = sync_pair.pair_files(pair, SHOOT)
            for cam, path in (("angle0", video), ("angle1", ref)):
                self.times[cam] = shoot3_eval.cached_times(path, d / f"times_{cam}.json", self.meta[cam]["frames"])
        self.app: dict[tuple[str, int], list[tuple[float, np.ndarray]]] = {}
        for r in self._jsonl(d / "appearance.jsonl"):
            self.app.setdefault((r["camera"], r["person_id"]), []).append((r["ms"], np.asarray(r["vec"])))

    @staticmethod
    def _jsonl(path: Path) -> list[dict]:
        if not path.exists():
            return []
        return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]

    @staticmethod
    def _by_frame(path: Path) -> dict[int, list]:
        out: dict[int, list] = {}
        if path.exists():
            for o in read_identities(path):
                out.setdefault(o.frame, []).append(o)
        return out

    @classmethod
    def _takes(cls, path: Path) -> list[TakeCandidate]:
        return [TakeCandidate.from_dict(r) for r in cls._jsonl(path)]

    def fps(self, cam: str) -> float:
        return self.meta[cam]["fps"]

    def ms(self, cam: str, idx: int) -> float:
        """장면 번호 → 그 카메라 시각(ms, 시차 전). 3차는 실제 장면 시각."""
        times = self.times.get(cam)
        if times:
            return times[max(0, min(idx, len(times) - 1))]
        return idx * 1000.0 / self.meta[cam]["fps"]

    def appearance(self, cam: str, offset: float, now_ms: float):
        def lookup(pid: int):
            best = None
            for ms, vec in self.app.get((cam, pid), []):
                if ms + offset <= now_ms + 1e-6:
                    best = vec
            return best
        return lookup

    def resolver(self, cam: str, upto_frame: int):
        alias = {m["from"]: m["into"] for m in self.merges[cam] if m.get("frame", 0) <= upto_frame}

        def resolve(pid: int) -> int:
            while pid in alias:
                pid = alias[pid]
            return pid
        return resolve


# ---------------------------------------------------------------------- 판정 재실행

IDENTITY_CHECK = False
"""judge 에서 신원 뒤바뀜 확인(RiskEngine consistency)을 켠다 (--identity-check). 실제 파이프라인에는 늘 들어가지만 judge 는
지금까지 안 넣었다 — 기본은 그대로 끔 (점수 체계 유지). 값은 실행 때 기록한 angle1/consistency.jsonl 에서 같은 장면의 것을 쓴다."""
LAST_JUDGE: dict = {"rows": [], "failed": [], "skipped": []}
"""마지막 judge 의 결과 — 채점한 짝, 실패한 짝({pair, error}), 기록이 없어 건너뛴 짝. scripts/regress.py 가 본다."""


def judge_pair(pair: str, base: AppConfig, offset_ms: float, band_map, use_detail: bool = True,
               sensor: bool = False, payments: bool = False, truth: dict | None = None) -> dict:
    """truth = load_truth() 결과. 안 주면 정답표를 읽는다 (오판 장면 보기처럼 한 짝씩 부르는 쪽을 위해)."""
    if truth is None:
        truth = load_truth()
    log = PairLog(pair)
    cfg = dual_config(base, pair, offset_ms)
    zdir = zones_dir(pair)
    floor = FloorMap.load(zdir / "floor.yaml")
    floor.foot_mode, floor.ankle_conf = cfg.zones.foot_point, cfg.zones.ankle_conf
    fz = FloorZoneMap(floor)
    m1, m0 = log.meta["angle1"], log.meta["angle0"]
    fz.resolve(m1["width"], m1["height"])
    feed = PaymentFeed.empty()
    if payments:
        # 결제 라벨(scripts/label_payments.py)의 완료된 결제만 결제 기록으로 — 계산대 체류 규칙은 끈다
        from label_payments import load_feed
        cfg.risk.payment_mode = "feed"
        feed = load_feed(pair, LABELS / "payments.csv")
        if SHOOT >= 3:
            # 상품 모델 기록 + 결제 기록이면 개수를 믿을 수 있다 (후속 61): 남는 결제로 다른 손님의 모자란 결제를 메우고 (일행 결제 · 결제가 남에게
            # 붙은 것), 그러고도 결제가 물건보다 적으면 '확인 필요'가 아니라 경보. 2차(일반 탐지 모델)는 집은 것을 자주 놓쳐 가짜 남는 결제가
            # 생긴다 — 안 켠다 (2차 C2: 미결제로 나간 손님이 남의 남는 결제로 메워졌다). --set risk.<이름>=false 로 끈다.
            for key in ("share_surplus_payments", "partial_payment_alert"):
                if not any(o.split("=")[0].strip() == f"risk.{key}" for o in OVERRIDES):
                    setattr(cfg.risk, key, True)
    now_frame = {"idx": -1}
    consistency = None
    if IDENTITY_CHECK:
        path = OUT / pair / "angle1" / "consistency.jsonl"
        if not path.exists():
            raise FileNotFoundError(f"{pair}: consistency.jsonl 없음 — --identity-check 는 그 기록이 있는 실행(2026-11-14 이후)에서만")
        values = {(r["frame"], r["person_id"]): r["value"] for r in PairLog._jsonl(path)}
        consistency = lambda pid: values.get((now_frame["idx"], pid))
    risk = RiskEngine(cfg.risk, fz, feed, consistency=consistency)
    detail_setup = yaml.safe_load((zdir / "angle0.yaml").read_text(encoding="utf-8"))
    slot_shelf = {z["name"]: detail_setup["shelves"][0]["name"] for z in detail_setup["zones"]}
    sensors = []
    # 쓸 레인: --sensor-lanes 로 준 것, 안 주면 그 회차의 믿을 수 있는 레인 (shoots.Shoot.sensor_lanes — 4차 L1·L2, 5차 L1~L3).
    # 못 믿는 레인(4차 L3)을 넣으면 그 레인의 '기록 없음'을 '꺼냄 없음'으로 읽는 규칙(fusion.sensor_other_agree)이 진짜 꺼냄을 버린다
    # (후속 89: 4차를 L1~L3 로 돌리면 T04 절도를 놓친다).
    lanes = SENSOR_LANES if SENSOR_LANES is not None else (shoots.get(SHOOT).sensor_lanes if SHOOT in shoots.SHOOTS else None)
    # 종류별 합침은 센서를 쓰는 레인의 종류에만 (--sensor 가 없거나 쓰지 않는 레인의 종류는 카메라가 센다)
    cfg.fusion.sensor_kinds = {lane: k for lane, k in cfg.fusion.sensor_kinds.items()
                               if sensor and (lanes is None or lane in lanes)}
    if sensor and SHOOT >= 3:
        # 실제 센서 로그 (angle0 시각 → +시차 = 공통 시각). lanes 로 레인 고름. 센서 로그가 있는 회차만 — 4 · 5차 (후속 84 · 89)
        import shoot3_eval
        if not shoots.get(SHOOT).sensor:
            raise ValueError(shoots.NO_SENSOR.format(shoot=SHOOT))
        sensors = shoot3_eval.load_sensor(LABELS / "sensor" / f"{pair}.csv", offset_ms, lanes)
    elif sensor:
        path = LABELS / "fake_sensor" / f"{pair}.csv"
        if path.exists():
            sensors = load_sensor_events(path)
    floor_raw = yaml.safe_load((zdir / "floor.yaml").read_text(encoding="utf-8")) or {}
    t0, t1 = log.times["angle0"], log.times["angle1"]
    judge = DualJudge(cfg.fusion, risk, floor, band_map,
                      TimeAxis(m0["fps"], offset_ms, tuple(t0) if t0 else None), TimeAxis(m1["fps"], 0.0, tuple(t1) if t1 else None),
                      m0["width"], (m1["width"], m1["height"]), slot_shelf, sensors, shelf_image_zones(floor_raw),
                      detail_point=detail_point_for(pair), detail_floor=detail_floor_map(detail_setup),
                      detail_height=m0["height"])
    judge.reset()
    products = overview_products(pair) if cfg.fusion.overview_count else None
    shelf_products = None
    if cfg.fusion.item_tracks_detail and cfg.fusion.item_tracks:
        if (OUT / pair / "angle0" / "product_items.jsonl").exists():
            shelf_products = overview_products(pair, "angle0")
        else:
            # 판정 · 최종 개수는 이 기록이 없어도 같다 (3 · 4차에서 잼) — 방문이 끝나기 전의 임시 개수만 전체 카메라 것으로 남는다
            print(f"  {pair}: 선반 카메라 상품 기록 없음 — 손에 든 것은 전체 카메라만으로 센다 "
                  "(만들기: scripts/products/product_overview_items.py --camera angle0)")
    if use_detail:
        from src.shelf.slot_diff import SlotChange
        for r in log.slot_changes:
            judge.fuser.note_slot_change(SlotChange(**{**r, "start_ms": r["start_ms"] + offset_ms,
                                                       "end_ms": r["end_ms"] + offset_ms}))
    # 공통 시각 순서로 두 카메라 장면을 섞는다 (파이프라인과 같은 순서)
    timeline = [(log.ms("angle1", i), "angle1", i) for i in range(0, m1["frames"], m1["stride"])]
    if use_detail:
        timeline += [(log.ms("angle0", i) + offset_ms, "angle0", i) for i in range(0, m0["frames"], m0["stride"])]
    timeline.sort()
    take_at = {cam: {} for cam in ("angle0", "angle1")}
    for cam in take_at:
        for t in log.takes[cam]:
            take_at[cam].setdefault(t.end_frame, []).append(t)
    visit_at: dict[int, list] = {}
    for v in log.visits:
        visit_at.setdefault(v["end_frame"], []).append(v)
    merges_seen: list[dict] = []
    pending_merges = sorted(log.merges["angle1"], key=lambda m: m.get("frame", 0))
    last = None
    for ms, cam, idx in timeline:
        if cam == "angle0":
            visits = []
            for v in visit_at.get(idx, []):
                v = dict(v)
                start, end = v.pop("start_ms") + offset_ms, v.pop("end_ms") + offset_ms
                visits.append((ShelfVisit(**v), start, end))
            # 아직 안 끝난 방문 (실제 실행에서는 선반 지도가 '가려진 중'이라고 알려 준다 — 기록에서는 방문의 시작 ~ 끝 장면 사이)
            still = [(v["start_ms"] + offset_ms, v["shelf"]) for v in log.visits if v["start_frame"] <= idx < v["end_frame"]]
            judge.detail_step(ms, log.ids["angle0"].get(idx, []), take_at["angle0"].get(idx, []), visits,
                              log.appearance("angle0", offset_ms, ms), log.resolver("angle0", idx), None, still,
                              shelf_products.get(idx, []) if shelf_products is not None else None)
        else:
            while pending_merges and pending_merges[0].get("frame", 0) <= idx:
                merges_seen.append(pending_merges.pop(0))
            frame = Frame(index=idx, timestamp="", pts_ms=ms, image=None, camera_id="angle1")
            now_frame["idx"] = idx
            judge.overview_step(frame, log.ids["angle1"].get(idx, []),
                                merges_seen, log.appearance("angle1", 0.0, ms), log.resolver("angle1", idx),
                                products.get(idx, []) if products is not None else None)
            last = frame
    resolve_end = log.resolver("angle1", m1["frames"])
    judge.finish(last, resolve_end)
    finals = [e for e in judge.events if e.level != RiskLevel.WARNING]
    levels = [e.level.value for e in finals]
    people = sum(1 for c in risk.book.customers.values() if c.seen_inside)
    # 손님별 마지막 판정은 나중에 합쳐진 신원을 한 사람으로 본다
    scored = score(pair, [(judge.final_id(e.person_id, resolve_end), e.level.value) for e in finals], people, truth)
    return {
        "pair": pair, "kind": kind(pair), "verdicts": levels, **scored,
        "reasons": [f"P{e.person_id} {e.level.value}: {e.reason}" for e in finals],
        "people": people,
        "identities": len({o.person_id for f in log.ids["angle1"].values() for o in f if o.person_id > 0}),
        "links": len(judge.linker.links), "unowned_takes": judge.unowned_takes, "swaps": judge.swaps,
        "actions": [a.describe() for a in risk.all_actions() if a.kind != "LOOK"],
        "payments": sum(1 for p in risk.book.payments if p.method in ("dwell", "checkout", "given")),
        "unmatched_payments": sum(1 for p in risk.book.payments if p.method == "unmatched"),
        "cancels": sum(1 for p in risk.book.payments if p.method == "cancel"),
        "shelf_events": [r.to_dict() for r in judge.fuser.records],
        "held": [{**h, "pid": judge.final_id(h["pid"], resolve_end)} for h in judge.held],
    }


def overview_products(pair: str, camera: str = "angle1") -> dict[int, list]:
    """전체 카메라 장면 번호 → 그 장면의 상품 상자 (scripts/products/product_overview_items.py 가 만든 angle1/product_items.jsonl).
    fusion.overview_count 를 켰을 때만 읽는다. 없으면 그 짝은 실패로 적힌다 — 조용히 선반 지도 개수로 돌아가지 않게.
    camera="angle0" 이면 선반 카메라의 모든 장면 기록 (같은 스크립트의 --camera angle0, fusion.item_tracks_detail 이 읽는다)."""
    path = OUT / pair / camera / "product_items.jsonl"
    if camera == "angle0" and not path.exists():
        raise FileNotFoundError(f"{pair}: angle0/product_items.jsonl 없음 — 선반 카메라의 모든 장면 상품 기록은 "
                                "scripts/products/product_overview_items.py --camera angle0 으로 만든다")
    if not path.exists():
        raise FileNotFoundError(f"{pair}: angle1/product_items.jsonl 없음 — fusion.overview_count (3차 기본) 는 "
                                "scripts/products/product_overview_items.py 로 전체 카메라 상품을 찾아 둔 기록에서만. "
                                "예전 기록(일반 탐지 모델)을 판정하려면 --set fusion.overview_count=false "
                                "--set fusion.overview_owner=false")
    return {r["frame"]: r["items"] for r in PairLog._jsonl(path)}


def load_band_map() -> tuple[float, float]:
    if SHOOT >= 3:
        import shoot3_eval
        a, b = shoot3_eval.load_band_map(ZONES / "band_map.yaml")
        return float(a), float(b)
    raw = yaml.safe_load((ZONES / "angle0.yaml").read_text(encoding="utf-8"))
    a, b = raw.get("band_map") or (1.0, 0.0)
    return float(a), float(b)


def check_payment_labels(todo: list[str], path: Path | None = None) -> list[str]:
    """--payments 전에: 라벨 줄이 없는 짝은 '결제 없음'으로 읽히므로 멈춘다. 확인 안 한 초안 짝 목록을 돌려준다."""
    from label_payments import label_state, load_labels
    labels = load_labels(path or LABELS / "payments.csv")
    state = {p: label_state(labels, p) for p in todo}
    missing = [p for p, s in state.items() if s == "missing"]
    if missing:
        raise SystemExit(f"결제 라벨 없는 짝: {', '.join(missing)} — scripts/label_payments.py 로 먼저 찍는다")
    drafts = [p for p, s in state.items() if s == "draft"]
    if drafts:
        print(f"주의: 확인 안 한 결제 초안(beep-draft) {len(drafts)}짝 — {', '.join(drafts)}")
    return drafts


def judge(pattern: str | None, use_detail: bool, sensor: bool, label: str = "", before: bool = False,
          payments: bool = False) -> list[dict]:
    base = AppConfig.load(ROOT / "config.yaml")
    if before:
        base.fusion.release_delay_seconds, base.fusion.unchanged_clears_all = 1.0, False
    table = SyncTable.load(LABELS / "sync.csv")
    band = load_band_map()
    truth = load_truth()
    rows, failed, skipped = [], [], []
    LAST_JUDGE.update(rows=rows, failed=failed, skipped=skipped)
    if payments:
        check_payment_labels([p for p in pairs(pattern) if (OUT / p / ".done").exists()])
    for pair in pairs(pattern):
        if not (OUT / pair / ".done").exists():
            skipped.append(pair)
            continue
        try:
            rows.append(judge_pair(pair, base, table.offset_ms(pair) or 0.0, band, use_detail, sensor, payments, truth))
        except PAIR_ERRORS as e:
            if SHOOT < 3:
                raise
            failed.append({"pair": pair, "error": f"{type(e).__name__}: {e}"})
    print_summary(summarize(rows), label)
    for f in failed:
        print(f"  실패  {f['pair']:6s} {f['error']} — 채점에서 뺌")
    for r in rows:
        # OK = 맞음, OK? = 정상인데 판정이 안 나와 맞음으로만 센 짝, XX = 틀림
        mark = "XX " if not r["correct"] else ("OK?" if r["no_verdict"] else "OK ")
        changed = "" if r["correct_last"] == r["correct"] else "  [마지막 판정 기준으로는 " + ("맞음" if r["correct_last"] else "틀림") + "]"
        people = f"{r['people']}" + ("" if r["people_ok"] in (True, None) else f"(정답 {r['people_expected']})")
        print(f"  {mark}{r['pair']:6s} 정답 {r['expected']:9s} {','.join(r['verdicts']) or '(판정 없음)'}{changed}  손님 {people}  짝 {r['links']}  "
              f"계산대 결제 {r['payments']}" + (f" 취소 {r['cancels']}" if r["cancels"] else "")
              + (f"  연결 못한 결제 {r['unmatched_payments']}" if r["unmatched_payments"] else "")
              + (f"  주인 없는 손 접촉 {r['unowned_takes']}" if r["unowned_takes"] else ""))
        if not r["correct"]:
            for reason in r["reasons"]:
                print(f"        {reason}")
            for a in r["actions"]:
                print(f"        행동: {a}")
    name = f"results{('_' + label.strip()) if label.strip() else ''}.json"
    (OUT / name).write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    if failed:
        (OUT / name.replace("results", "failed")).write_text(json.dumps(failed, ensure_ascii=False, indent=1), encoding="utf-8")
    return rows


# ---------------------------------------------------------------------- 시차·띠 축 맞추기

def _tracks(log: PairLog):
    """한 명만 보이는 장면의 (ms, 위치): 선반 카메라 x(화면 비율), 전체 카메라 띠 위치."""
    floor = FloorMap.load(zones_dir(log.pair) / "floor.yaml")
    m1, m0 = log.meta["angle1"], log.meta["angle0"]
    point = detail_point_for(log.pair)
    a0 = []
    for idx, obs in sorted(log.ids["angle0"].items()):
        obs = [o for o in obs if o.person_id > 0]
        if len(obs) == 1:
            b = obs[0].bbox
            x = point(b, m0["width"]) if point else (b[0] + b[2]) / 2.0 / m0["width"]
            a0.append((log.ms("angle0", idx), x))
    a1 = []
    for idx, obs in sorted(log.ids["angle1"].items()):
        obs = [o for o in obs if o.person_id > 0]
        if len(obs) == 1:
            p = floor.foot_on_floor(obs[0].bbox, m1["width"], m1["height"])
            band = floor.band_position(p)
            if band is not None and -0.3 <= band <= 1.6:
                a1.append((log.ms("angle1", idx), band))
    return a0, a1


def _pairs_at(a0, a1, offset: float, tol: float = 80.0):
    xs, ys = [], []
    j = 0
    for ms, x in a0:
        t = ms + offset
        while j + 1 < len(a1) and a1[j + 1][0] <= t:
            j += 1
        best = min((a1[k] for k in (j, j + 1) if k < len(a1)), key=lambda s: abs(s[0] - t), default=None)
        if best is not None and abs(best[0] - t) <= tol:
            xs.append(x)
            ys.append(best[1])
    return np.asarray(xs), np.asarray(ys)


MIN_SYNC_SAMPLES = 60
MIN_SYNC_CORR = 0.6


def sync(pattern: str | None, max_lag_s: float = 3.0) -> None:
    """선반 카메라의 손님 x 와 전체 카메라의 띠 위치는 같은 움직임을 본다 → 상관이 가장 큰 시차.

    한 명만 보이는 장면이 적거나(표본 < 60) 상관이 낮으면(< 0.6) 그 값은 믿지 않고
    믿을 만한 짝들의 시차 중앙값을 쓴다 (method=trajectory-fallback).
    """
    table = SyncTable.load(LABELS / "sync.csv")
    found: dict[str, tuple[float, float, int]] = {}
    for pair in pairs(pattern):
        if not (OUT / pair / ".done").exists():
            continue
        row = table.rows.get(pair)
        if row and row.method == "manual":
            continue
        log = PairLog(pair)
        a0, a1 = _tracks(log)
        best = (0.0, 0.0, 0)
        for lag in np.arange(-max_lag_s * 1000, max_lag_s * 1000 + 1, 100.0):
            xs, ys = _pairs_at(a0, a1, lag)
            if len(xs) < 20 or xs.std() < 1e-3 or ys.std() < 1e-3:
                continue
            corr = abs(float(np.corrcoef(xs, ys)[0, 1]))
            if corr > best[1]:
                best = (float(lag), corr, len(xs))
        found[pair] = best
    good = [v[0] for v in found.values() if v[2] >= MIN_SYNC_SAMPLES and v[1] >= MIN_SYNC_CORR]
    fallback = float(np.median(good)) if good else 0.0
    for pair, (lag, corr, n) in found.items():
        video, ref = sync_pair.pair_files(pair, SHOOT)
        ok = n >= MIN_SYNC_SAMPLES and corr >= MIN_SYNC_CORR
        note = f"손님 위치 상관 {corr:.2f} (표본 {n})" + ("" if ok else f" — 믿기 어려워 중앙값 {fallback:+.0f}ms 사용 (추정 {lag:+.0f}ms)")
        table.upsert(SyncRow(pair, f"1(angle0)/{video.name}", f"1(angle1)/{ref.name}", lag if ok else fallback,
                             "trajectory" if ok else "trajectory-fallback", "", note + " — 확인 필요"))
        print(f"{pair}: {(lag if ok else fallback):+.0f}ms  {note}", flush=True)
    table.save(LABELS / "sync.csv")


SYNC_TRUSTED = ("trajectory", "manual", "audio", "audio+chime", "chime")
"""띠 축을 맞출 때 믿는 시차 방식 (sync.csv 의 method). 4차는 소리로 맞춘다 — 소리가 약했던 짝(audio-low)은 뺀다."""


def calibrate(pattern: str = "N*") -> None:
    """정상 영상(한 명)에서 선반 카메라 x → 띠 위치 1차식을 맞춘다 (시차 반영)."""
    table = SyncTable.load(LABELS / "sync.csv")
    xs_all, ys_all = [], []
    for pair in pairs(pattern):
        if not (OUT / pair / ".done").exists():
            continue
        row = table.rows.get(pair)
        if row is None or row.method not in SYNC_TRUSTED:
            continue   # 시차를 믿을 수 없는 짝은 빼고 맞춘다
        try:
            a0, a1 = _tracks(PairLog(pair))
        except PAIR_ERRORS as e:
            if SHOOT < 3:
                raise
            print(f"  {pair}: 실패 {type(e).__name__}: {e} — 빼고 맞춤")
            continue
        xs, ys = _pairs_at(a0, a1, row.offset_ms)
        xs_all += list(xs)
        ys_all += list(ys)
    xs, ys = np.asarray(xs_all), np.asarray(ys_all)
    if len(xs) < 2:
        raise SystemExit(f"띠 축을 맞출 표본이 없습니다 — '{pattern}' 중 기록이 끝났고 시차 방식이 {SYNC_TRUSTED} 인 짝이 없습니다")
    a, b = np.polyfit(xs, ys, 1)
    resid = np.abs(ys - (a * xs + b))
    corr = np.corrcoef(xs, ys)[0, 1]
    print(f"띠 축 변환: band = {a:.3f}·x + {b:.3f}  (표본 {len(xs)}, 중앙 오차 {np.median(resid):.3f}, 상관 {corr:.2f})")
    if SHOOT >= 3:
        import shoot3_eval
        shoot3_eval.save_band_map(a, b, f"dual_eval.py --shoot {SHOOT} calibrate ({pattern}): 표본 {len(xs)}, 중앙 오차 "
                                        f"{np.median(resid):.3f}, 상관 {corr:.2f}. 입력 x = area_setting 좌표로 옮긴 선반 카메라 사람 위치",
                                  ZONES / "band_map.yaml")
        _PAIR_ZONES.clear()   # 영상별 구역 파일에 새 band_map 이 들어가게 다음에 다시 만든다
        return
    path = ZONES / "angle0.yaml"
    text = path.read_text(encoding="utf-8")
    lines = [f"band_map: [{a:.4f}, {b:.4f}]" if l.startswith("band_map:") else l for l in text.splitlines()]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("stage", choices=["run", "replay", "sync", "calibrate", "judge"])
    ap.add_argument("--record-cache", action="store_true",
                    help="run: 화면을 보는 계산(탐지·추적·외형 벡터·선반)을 <짝>/cache 에 저장 — 나중에 replay 로 영상 없이 다시 계산")
    ap.add_argument("--from", dest="replay_from", metavar="폴더",
                    help="replay: 저장분이 있는 실행 폴더 이름 (outputs/ 아래). 결과는 --out 에 쓴다")
    ap.add_argument("--identity-check", action="store_true",
                    help="judge: 신원 뒤바뀜 확인을 넣는다 (실제 파이프라인과 같게, 기본 끔)")
    ap.add_argument("--only")
    ap.add_argument("--detail-off", action="store_true")
    ap.add_argument("--sensor", action="store_true")
    ap.add_argument("--label", default="")
    ap.add_argument("--before", action="store_true",
                    help="C1·C12 를 보고 고치기 전 규칙으로 (손 접촉 1.0초 뒤 주인 결정, 다른 손님 손 뻗기는 안 지움)")
    ap.add_argument("--out", help="기록 폴더 이름 (outputs/ 아래, 기본 dual_eval) — 설정을 바꿔 따로 돌려 비교할 때")
    ap.add_argument("--zones", help="구역 폴더 (floor.yaml·angle0.yaml, 기본 zones/store01_dual) — 구역 편집 페이지의 초안으로 판정할 때")
    ap.add_argument("--set", action="append", default=[], metavar="절.키=값",
                    help="config.yaml 값을 이번 실행만 바꿈, 예: identity.track_gap_recheck_seconds=1.0")
    ap.add_argument("--overview-pose", action="store_true",
                    help="'전체 카메라 팔 뻗기'를 판정에 넣음 (기본 끔, D-19). 전체 카메라 관절 모델은 이제 기본")
    ap.add_argument("--overview-detector", choices=["yolo-pose", "yolo"], default="yolo-pose",
                    help="전체 카메라 탐지 모델 (run 단계, 기본 yolo-pose — 발목 발 점용). yolo 는 11-08 까지의 기본")
    ap.add_argument("--all-edges", action="store_true",
                    help="가장자리 규칙을 네 변 모두에 (늘 잘리는 변을 빼기 전, C-18 비교용)")
    ap.add_argument("--tentative", type=float, default=0.0, metavar="초",
                    help="전체 카메라 새 신원을 임시로 두고, 발이 매장 안 바닥에 이만큼 연속으로 있어야 정식으로 (C-11, run 단계)")
    ap.add_argument("--sensor-lanes", help="--sensor: 쓸 레인 쉼표 (기본 그 회차의 믿을 수 있는 레인 — 4차 L1,L2 · 5차 L1,L2,L3)")
    ap.add_argument("--shoot", type=int, choices=sorted(RECORDS), default=2,
                    help="촬영 회차 (기본 2). 3 = 2026-11-11 3차, 4 = 2026-11-19 4차")
    ap.add_argument("--payments", action="store_true",
                    help="계산대 체류 대신 결제 라벨(<라벨 폴더>/payments.csv, scripts/label_payments.py)을 결제 기록으로")
    args = ap.parse_args()
    global OUT, OVERRIDES, OVERVIEW_POSE, OVERVIEW_DETECTOR, TENTATIVE, ZONES, IDENTITY_CHECK
    set_profile(args.shoot)
    if args.sensor and args.shoot >= 3:
        import shoots
        if not shoots.get(args.shoot).sensor:
            ap.error(shoots.NO_SENSOR.format(shoot=args.shoot))
    global SENSOR_LANES
    SENSOR_LANES = tuple(x.strip() for x in args.sensor_lanes.split(",")) if args.sensor_lanes else None
    OVERVIEW_POSE = args.overview_pose
    OVERVIEW_DETECTOR = args.overview_detector
    TENTATIVE = args.tentative
    if args.all_edges:
        for cam in EDGE_SIDES:
            EDGE_SIDES[cam] = ["left", "top", "right", "bottom"]
    if args.out:
        OUT = ROOT / "outputs" / args.out
    if args.zones:
        ZONES = Path(args.zones).resolve()
    OVERRIDES = args.set
    IDENTITY_CHECK = args.identity_check
    if args.stage == "run":
        run(args.only, record=args.record_cache)
    elif args.stage == "replay":
        if not args.replay_from or not args.out:
            ap.error("replay 에는 --from <저장분 폴더> 와 --out <쓸 폴더> 가 필요합니다")
        source = ROOT / "outputs" / args.replay_from
        if source.resolve() == OUT.resolve():
            ap.error("replay 의 --out 은 --from 과 달라야 합니다 (저장분이 있는 기록을 덮어쓰지 않게)")
        run(args.only, replay_from=source)
    elif args.stage == "sync":
        sync(args.only)
    elif args.stage == "calibrate":
        calibrate(args.only or "N*")
    else:
        judge(args.only, not args.detail_off, args.sensor, args.label, args.before, args.payments)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
