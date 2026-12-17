"""카메라 2대 평가 기록 → '오판 장면 보기' 페이지 데이터 (outputs/review/).

각 설정(기준선·가장자리 변+다시 판정·전체 카메라 관절 …)의 기록을 dual_eval 과 같은 방식으로 다시 판정하고,
그 과정의 사람 상자·신원·관절·짝·손 접촉·선반 변화·판정을 장면 번호(공통 시각)별로 적어 둔다.
페이지는 원본 영상 위에 이것을 그려 '모델이 어디서 어떻게 잘못 봤는지'를 눈으로 보게 한다.

    python scripts/review_export.py                 # 전부
    python scripts/review_export.py --only C12,T2   # 일부 쌍만
    python scripts/review_serve.py                  # 페이지 열기

결과(outputs/review/)와 영상은 저장소에 올리지 않는다.
"""
from __future__ import annotations

import argparse
import csv
import json
import shutil
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import dual_eval  # noqa: E402
import sync_pair  # noqa: E402
from src.core.config import AppConfig  # noqa: E402
from src.inputs.sync import SyncTable  # noqa: E402
from src.zones.floor import FloorMap  # noqa: E402

REVIEW = ROOT / "outputs" / "review"
REPO = ROOT.parents[1]

RUNS = [
    # key, 기록 폴더, 판정 때 옵션, 이름, 설명
    ("base", "dual_eval_base", {}, "기준선",
     "11-04 기준선. 가장자리 규칙이 네 변 모두, 되살아난 번호 다시 판정 없음."),
    ("edge", "dual_eval_edge", {}, "가장자리 변만",
     "카메라별 가장자리 변(전체 카메라 위쪽·선반 카메라 아래쪽 제외). 다시 판정 없음."),
    ("ankle", "dual_eval_pose3", {}, "관절 모델 + 발목 발 점 + 사용자 구역 (현재 기본)",
     "전체 카메라 yolov8n-pose, 바닥 구역 판단은 발목(B-15), 구역은 사용자가 편집 페이지에서 실제 바닥 자리에 맞춰 그린 것 + 외투 큰 상자용 사람 아님 영역(11-09). 팔 뻗기는 끔. 지금 카메라 2대 기본 설정."),
    ("edgegap", "dual_eval_edgegap", {"set": ["zones.foot_point=bbox"]}, "가장자리 변 + 다시 판정 (11-08 까지 기본)",
     "기존 탐지 모델(yolov8n), 상자 아래 가운데 발 점. 가장자리 변 + 1초 넘게 끊겼다 되살아난 추적 번호는 신원 다시 판정(3판) + 선반 앞 후보가 한 명이면 외형 0.85 이상으로 두 카메라 짝(11-07). 구역은 지금 적용본으로 판정하므로 그때 점수(32/38)와 다름."),
    ("posonly", "dual_eval_edgegap", {"set": ["zones.foot_point=bbox"], "fusion": {"solo_appearance_min": 0.0}}, "두 카메라 짝을 위치로만 (11-07 전)",
     "현재 기본과 같고, 두 카메라 짝을 위치 점수로만 정함(외형은 0.3 보조). 선반 카메라 띠 위치가 어긋나면 외형이 높아도 '짝 없음'."),
    ("tent", "dual_eval_tent", {}, "+ 임시 신원 1초",
     "가장자리 변 + 다시 판정 + 전체 카메라 새 신원은 임시로 두고 발이 매장 안 바닥에 1초 있어야 정식(대조·나중에 합치기 상대)."),
    ("gap1", "dual_eval_gap", {}, "다시 판정 1판 (가장자리 변 없음)",
     "되살아난 번호를 새 번호처럼 다시 판정. 가장자리 변 없이 시험 — C21 을 쪼갬."),
    ("gap3", "dual_eval_gap3", {}, "다시 판정 3판 (가장자리 변 없음)",
     "원래 주인 우대·가장자리면 미룸·작으면 보류. 가장자리 변 없이는 늘 '미룸'이라 효과 없음."),
    ("pose_reach", "dual_eval_pose", {"pose": True, "reach_takes": True, "set": ["zones.foot_point=bbox"]}, "관절 + 팔 뻗기를 집기로 (처음 구현)",
     "전체 카메라 yolov8n-pose. 팔 뻗기를 주인 정하기 + 손 뻗기(집기 행동)로 넘김 — C 거짓 경보 4개."),
    ("pose_owner", "dual_eval_pose", {"pose": True, "set": ["zones.foot_point=bbox"]}, "관절 + 팔 뻗기는 주인 정하기만",
     "전체 카메라 yolov8n-pose. 팔 뻗기는 주인 정하기에만 (지금 코드의 관절 켬 동작)."),
]

KP_KEEP = (5, 6, 7, 8, 9, 10, 15, 16)   # 어깨·팔꿈치·손목 (왼, 오) + 발목 (구역 편집 페이지의 발목 발 점, 2026-11-08)


# ---------------------------------------------------------------------- 판정 다시 돌리며 내부 붙잡기

class _Capture:
    judge = None


def _capturing(cls):
    class Captured(cls):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            _Capture.judge = self
    return Captured


dual_eval.DualJudge = _capturing(dual_eval.DualJudge)


def judge_with(run_dir: str, opts: dict, pair: str, base: AppConfig, table: SyncTable, band) -> tuple[dict, object]:
    dual_eval.RUN.out = ROOT / "outputs" / run_dir
    dual_eval.RUN.overrides = list(opts.get("set") or [])   # 예전 설정 기록은 그때의 발 점(상자)으로
    if opts.get("pose"):   # 매장 카메라 팔 뻗기를 판정에 넣은 옛 보기
        dual_eval.RUN.overrides.append("fusion.overview_reach_seconds=0.3")
    b = base
    if opts.get("reach_takes") or opts.get("fusion"):
        from copy import deepcopy
        b = deepcopy(base)
        if opts.get("reach_takes"):
            b.fusion.overview_reach_takes = True
        for k, v in (opts.get("fusion") or {}).items():
            setattr(b.fusion, k, v)
    # sensor · lanes · payments: 센서 로그 · 결제 기록을 넣은 판정 (4차 보기). 안 주면 지금까지처럼 영상만.
    dual_eval.RUN.sensor_lanes = tuple(opts["lanes"]) if opts.get("lanes") else None
    result = dual_eval.judge_pair(pair, b, table.offset_ms(pair) or 0.0, band,
                                  sensor=bool(opts.get("sensor")), payments=bool(opts.get("payments")))
    return result, _Capture.judge


# ---------------------------------------------------------------------- 기록 → 보기 데이터

def _edge_sides(bbox, w, h, margin=0.02) -> str:
    x1, y1, x2, y2 = bbox
    s = ""
    if x1 <= margin * w:
        s += "L"
    if y1 <= margin * h:
        s += "T"
    if x2 >= (1 - margin) * w:
        s += "R"
    if y2 >= (1 - margin) * h:
        s += "B"
    return s


def _floor_row(found) -> list | None:
    """DualJudge.floor_point 의 (점, 방향) → [x, y] 또는 [x, y, dx, dy] (cm). 지평선 너머면 None."""
    point, ray = found
    if point is None:
        return None
    out = [round(point[0], 1), round(point[1], 1)]
    return out + [round(ray[0], 3), round(ray[1], 3)] if ray is not None else out


def _tracks(log, cam: str, resolve, floor_of=None, resolve_at=None) -> dict:
    """floor_of(관찰) → (바닥 점 cm, 발목이 안 보일 때의 방향). 주면 줄 끝([10])에 발의 바닥 좌표를 싣는다 (3차 — 바닥 위 짝 그림).
    resolve_at(장면 번호, 신원) → 그 장면에 그릴 번호. 주면 resolve 대신 쓴다 (번호 맞바뀜을 되돌린 짝 — _store_ids)."""
    m = log.meta[cam]
    frames = {}
    for idx, obs in sorted(log.ids[cam].items()):
        rows = []
        for o in obs:
            x1, y1, x2, y2 = (round(v) for v in o.bbox)
            kp = []
            if o.keypoints:
                for j in KP_KEEP:
                    x, y, c = o.keypoints[j]
                    kp += [round(x), round(y), round(c * 100)]
            rows.append([
                o.person_id,
                o.person_id if o.person_id <= 0 else (resolve_at(idx, o.person_id) if resolve_at else resolve(o.person_id)),
                o.track_id,
                x1, y1, x2, y2,
                int(bool(o.is_new)) | (int(bool(o.stitched)) << 1),
                None if o.matched_similarity is None else round(o.matched_similarity, 3),
                kp,
            ])
            if floor_of is not None:
                rows[-1].append(_floor_row(floor_of(o)) if o.person_id > 0 else None)
        frames[idx] = rows
    out = {"fps": m["fps"], "stride": m["stride"], "frames_total": m["frames"], "w": m["width"],
           "h": m["height"], "frames": frames,
           "end_ms": round(log.ms(cam, m["frames"] - 1) + 1000.0 / m["fps"])}
    if log.times.get(cam):
        # 3차: 장면을 빠뜨린 영상이라 번호 ÷ fps 가 실제 시각이 아니다 — 기록이 있는 장면의 실제 시각(ms, 시차 전)을 함께 싣는다
        out["ms"] = {idx: round(log.ms(cam, idx), 1) for idx in frames}
    return out


def _store_ids(log, judge, resolve_end):
    """전체 카메라가 번호를 뒤바꿔 붙인 것을 판정이 되돌린 짝(fusion.swap_repair)에서: (장면 번호, 화면 신원) → 그 장면에 그릴 매장 신원.
    되돌린 적이 없으면 None — 화면 신원을 끝까지 합친 번호(resolve_end) 그대로 그린다.
    바꿔 읽기는 판정이 알아챈 때(found_ms)가 아니라 번호가 바뀐 때부터 그린다 — 화면에서 사람과 번호가 계속 맞게.
    번호가 바뀐 때 = seen_ms (fusion.swap_since_confusion: 합쳐졌던 사람의 상자가 다시 생긴 때 · fusion.swap_ask_detail: 그 상자가
    사라진 때 — 그동안 남은 상자는 앞사람이었다), 없으면 ms (짝이 뒤집힌 조각의 시작)."""
    if not judge.swaps:
        return None
    swaps = sorted(judge.swaps, key=lambda s: s["ms"])
    book = judge.risk.book

    def at(idx: int, pid: int) -> int:
        ms = log.ms("angle1", idx)
        store = {}
        for s in swaps:
            if s.get("seen_ms", s["ms"]) <= ms + 1e-6:
                (screen_a, screen_b), (a, b) = s["screen"], s["store"]
                store[screen_a], store[screen_b] = b, a
        renamed = store.get(log.resolver("angle1", idx)(pid))
        return resolve_end(pid) if renamed is None else book.resolve(renamed)
    return at


def _births(log, cam: str) -> list[dict]:
    """새 신원이 생긴 순간 — 가장자리에 닿아 즉시 대조를 건너뛰었는지 (C-21)."""
    m = log.meta[cam]
    seen, out = set(), []
    for idx, obs in sorted(log.ids[cam].items()):
        for o in obs:
            if o.person_id > 0 and o.person_id not in seen:
                seen.add(o.person_id)
                out.append({"pid": o.person_id, "frame": idx, "ms": round(log.ms(cam, idx), 1),
                            "edge": _edge_sides(o.bbox, m["width"], m["height"]), "track": o.track_id,
                            "sim": None if o.matched_similarity is None else round(o.matched_similarity, 3)})
    return out


def _revivals(log, cam: str, gap_ms: float = 1000.0) -> list[dict]:
    """추적 번호가 1초 넘게 끊겼다 되살아난 순간 (C-22)."""
    last, out = {}, []
    for idx, obs in sorted(log.ids[cam].items()):
        ms = log.ms(cam, idx)
        for o in obs:
            prev = last.get(o.track_id)
            if prev is not None and ms - prev[0] > gap_ms:
                out.append({"track": o.track_id, "ms": round(ms, 1), "gap_ms": round(ms - prev[0]),
                            "before_pid": prev[1], "after_pid": o.person_id})
            last[o.track_id] = (ms, o.person_id)
    return out


def _shelf_items(run_dir: str, pair: str, w: int, h: int, fps: float, offset: float, ms_of=None) -> list:
    """[장면 번호, 물건들, 그 장면의 선반 카메라 시각(ms, ms_of 를 줄 때)]."""
    return _item_rows(ROOT / "outputs" / run_dir / pair / "angle0" / "shelf_items.jsonl", ms_of)


def _overview_items(run_dir: str, pair: str, ms_of) -> list:
    """전체 카메라에서 찾은 상품 (scripts/products/product_overview_items.py 가 남긴 것) — [장면 번호, 상품들, 그 장면의 시각(ms)].
    보기만 한다 — 판정에는 안 들어간다. 기록이 없으면 빈 목록."""
    return _item_rows(ROOT / "outputs" / run_dir / pair / "angle1" / "product_items.jsonl", ms_of)


def _item_rows(p: Path, ms_of=None) -> list:
    """물건 기록 한 파일 → 화면용 줄. 점수 0.25 미만은 뺀다."""
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        items = [[n, round(x1), round(y1), round(x2), round(y2), round(c * 100)]
                 for n, x1, y1, x2, y2, c in r["items"] if c >= 0.25]
        out.append([r["frame"], items] + ([round(ms_of(r["frame"]), 1)] if ms_of else []))
    return out


def _zones(m1: dict, m0: dict, zdir: Path | None = None) -> dict:
    zdir = zdir or ROOT / "zones" / "store01_dual"
    floor_raw = yaml.safe_load((zdir / "floor.yaml").read_text(encoding="utf-8"))
    floor = FloorMap.load(zdir / "floor.yaml")
    w1, h1 = m1["width"], m1["height"]
    over = [{"name": z.name, "type": getattr(z.type, "value", str(z.type)),
             "poly": [[round(x), round(y)] for x, y in floor.image_polygon(z, w1, h1)]} for z in floor.zones]
    shelf_img = [[[round(x * w1), round(y * h1)] for x, y in poly] for poly in floor_raw.get("shelf_image") or []]
    ignore = [[round(v * (w1 if i % 2 == 0 else h1)) for i, v in enumerate(r)] for r in floor_raw.get("ignore_image") or []]
    d = yaml.safe_load((zdir / "angle0.yaml").read_text(encoding="utf-8"))
    w0, h0 = m0["width"], m0["height"]
    slots = [{"name": z["name"], "poly": [[round(x * w0), round(y * h0)] for x, y in z["polygon"]]} for z in d["zones"]]
    shelves = [{"name": s["name"], "box": [round(s["box"][0] * w0), round(s["box"][1] * h0),
                                            round(s["box"][2] * w0), round(s["box"][3] * h0)],
                **({"poly": [[round(x * w0), round(y * h0)] for x, y in s["polygon"]]} if s.get("polygon") else {})}
               for s in d["shelves"]]
    return {"overview": over, "shelf_image": shelf_img, "ignore": ignore, "slots": slots, "shelves": shelves}


def _snap(vx: float, vy: float) -> list[int]:
    """방향을 바닥 축 하나로 (±x 또는 ±y)."""
    return [1 if vx > 0 else -1, 0] if abs(vx) >= abs(vy) else [0, 1 if vy > 0 else -1]


def _floor_view(judge) -> dict:
    """바닥 지도(위에서 본 그림)를 그릴 자료: 구역(cm), 보정점, 그리고 전체 카메라 화면과 같은 방향으로 놓는 축.

    right·down = 그림의 오른쪽·아래쪽이 바닥 좌표의 어느 축인가 — 전체 카메라 화면의 오른쪽·아래쪽(카메라 쪽)과 맞춘다.
    """
    fm = judge.floor
    a, b = fm.to_floor(0.4, 0.8), fm.to_floor(0.6, 0.8)
    near, far = fm.to_floor(0.5, 0.9), fm.to_floor(0.5, 0.7)
    right = _snap(b[0] - a[0], b[1] - a[1])
    down = _snap(near[0] - far[0], near[1] - far[1])
    if (right[0] != 0) == (down[0] != 0):   # 둘이 같은 축으로 떨어지면(카메라가 비스듬히) 아래쪽을 남은 축으로
        dx, dy = near[0] - far[0], near[1] - far[1]
        down = [0, 1 if dy > 0 else -1] if right[0] != 0 else [1 if dx > 0 else -1, 0]
    return {
        "zones": [{"name": z.name, "type": getattr(z.type, "value", str(z.type)),
                   "poly": [[round(x, 1), round(y, 1)] for x, y in z.polygon]} for z in fm.zones],
        "marks": [[round(x, 1), round(y, 1)] for x, y in fm.floor_points],
        "right": right, "down": down,
        "max_gap": judge.config.max_floor_gap_cm, "slack": judge.config.ray_slack_cm,
    }


def _link_gaps(links: list[dict], tracks: dict, offset: float, tol_ms: float) -> None:
    """맺은 짝마다 그 조각에서 두 카메라 발의 바닥 위 거리를 적어 넣는다 (줄 끝의 바닥 좌표가 있을 때).

    gap = 조각 안 표본들의 거리 중앙값(cm, 허용 여유를 빼기 전 그대로), hidden = 한쪽이라도 발목이 안 보여 방향으로만 잰 표본의 비율.
    판정(src/fusion/cross_view.py)과 같은 거리 식을 쓴다. 같은 때 두 화면 표본이 없으면 적지 않는다.
    """
    import statistics

    from src.fusion.cross_view import _Sample, floor_distance

    samples: dict[str, dict[int, list]] = {}
    for cam, shift in (("angle0", offset), ("angle1", 0.0)):
        tr, by = tracks[cam], {}
        for idx, rows in tr["frames"].items():
            ms = (tr["ms"][idx] if "ms" in tr else idx * 1000.0 / tr["fps"]) + shift
            for r in rows:
                if len(r) > 10 and r[10]:
                    f = r[10]
                    s = _Sample(ms, None, (f[0], f[1]), (f[2], f[3]) if len(f) == 4 else None)
                    for pid in {r[0], r[1]}:   # 짝은 맺을 때의 번호로 적힌다 — 나중에 합쳐진 번호로도 찾게
                        by.setdefault(pid, []).append(s)
        samples[cam] = by
    for link in links:
        mine = [s for s in samples["angle0"].get(link["detail"], []) if link["start"] <= s.pts_ms <= link["end"]]
        others = [s for s in samples["angle1"].get(link["overview"], [])
                  if link["start"] - tol_ms <= s.pts_ms <= link["end"] + tol_ms]
        gaps, hidden = [], 0
        for s in mine:
            near = min(others, key=lambda o: abs(o.pts_ms - s.pts_ms), default=None)
            if near is None or abs(near.pts_ms - s.pts_ms) > tol_ms:
                continue
            gaps.append(floor_distance(s, near))
            hidden += s.ray is not None or near.ray is not None
        if gaps:
            link["gap"] = round(statistics.median(gaps), 1)
            link["hidden"] = round(hidden / len(gaps), 2)


def export_pair(key: str, run_dir: str, opts: dict, pair: str, base, table, band, truth) -> dict | None:
    built = pair_data(key, run_dir, opts, pair, base, table, band, truth)
    if built is None:
        return None
    data, result = built
    out = REVIEW / "data" / key / f"{pair}.js"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(f"HE.loaded({json.dumps(key + '/' + pair)}, {json.dumps(data, ensure_ascii=False, separators=(',', ':'))});\n",
                   encoding="utf-8")
    return {"verdicts": result["verdicts"], "correct": result["correct"], "people": result["people"]}


def pair_data(key: str, run_dir: str, opts: dict, pair: str, base, table, band, truth) -> tuple[dict, dict] | None:
    """한 짝의 기록을 다시 판정하며 보기 데이터를 만든다 → (보기 데이터, dual_eval 채점 결과). 파일은 쓰지 않는다.

    오판 장면 보기(export_pair)와 분석 도구(workbench/data.py)가 함께 쓴다.
    """
    d = ROOT / "outputs" / run_dir / pair
    if not (d / ".done").exists():
        return None
    result, judge = judge_with(run_dir, opts, pair, base, table, band)
    log = dual_eval.PairLog(pair)
    m1, m0 = log.meta["angle1"], log.meta["angle0"]
    f0 = m0["fps"]
    offset = table.offset_ms(pair) or 0.0
    r1 = log.resolver("angle1", m1["frames"])
    r0 = log.resolver("angle0", m0["frames"])
    risk = judge.risk
    video, ref = sync_pair.pair_files(pair, dual_eval.RUN.shoot)

    def ov_ms(frame):
        return round(log.ms("angle1", frame), 1)

    def detail_ms(frame):
        return round(log.ms("angle0", frame) + offset)

    events = [{"pid": e.person_id, "level": e.level.value, "zone": e.zone, "ms": round(e.time_sec * 1000.0, 1),
               "reason": e.reason, "bbox": [round(v) for v in e.bbox], "taken": e.taken, "paid": e.paid,
               "unpaid": e.unpaid} for e in judge.events]
    actions = [{"pid": a.person_id, "kind": a.kind, "name": a.name, "count": a.count, "evidence": a.evidence,
                "detail": a.detail, "start": ov_ms(a.start_frame), "end": ov_ms(a.end_frame),
                "text": a.describe()} for a in risk.all_actions()]
    customers = {pid: {"inside": c.seen_inside, "first": round(c.first_seen_ms), "last": round(c.last_seen_ms),
                       "paid": c.paid_items + c.dwell_paid_items}
                 for pid, c in risk.book.customers.items()}
    payments = [{"ms": round(p.time_sec * 1000.0), "items": p.items, "pid": p.person_id,
                 "method": getattr(p, "method", "")} for p in risk.book.payments]
    # 짝은 맺을 때의 번호로 적힌다. 화면의 상자·띠는 나중에 합친 뒤 번호(r0·r1)로 그리므로 짝도 그 번호로 내보낸다 —
    # 안 그러면 합쳐지기 전 구간이 '짝 없음'으로 보인다 (A-19: 3차 C15 선반 화면 3 → 2, 24~28.8초).
    # 전체 카메라 번호 맞바뀜을 되돌린 짝이면 짝·상자 모두 매장 신원으로 (final_id · _store_ids)
    links = [{"start": round(l.start_ms), "end": round(l.end_ms), "detail": r0(l.detail_id),
              "overview": judge.final_id(l.overview_id, r1),
              "score": round(l.score, 2), "pos": None if l.position is None else round(l.position, 2),
              "app": None if l.appearance is None else round(l.appearance, 2)} for l in judge.linker.links]
    takes0 = [{"pid": t.person_id, "zone": t.zone, "start": detail_ms(t.start_frame), "end": detail_ms(t.end_frame)}
              for t in log.takes["angle0"]]
    # 전체 카메라가 손에 든 상품을 본 기록 (fusion.overview_instant): 확정한 때부터, 그 시간을 덮는 선반 방문이 끝날 때까지 먼저 센 것
    held = [{"pid": h["pid"], "name": h["name"], "seen": round(h["seen_ms"]), "ms": round(h["ms"]), "counted": h["counted"],
             "why": h["why"], "until": None if h["until_ms"] is None else round(h["until_ms"]),
             "end": h.get("end", ""), "cam": h.get("cam", ""),
             # 센서 기록이 온 순간 먼저 센 줄 (cam = "sensor", fusion.sensor_instant): count = +1 꺼냄 · −1 되돌림, how = 주인 근거.
             # by = "sensor" 는 카메라 줄을 센서가 대신 세게 된 것 (until = 센서 기록이 온 때, 또는 처음부터 안 셈)
             # sure = 그 순간에 사람을 확실히 정했다 — 꺼냄은 방문 끝에 주인을 다시 정하지 않고 (후속 103), 되돌림은 방문의 주인이
             # 따로 있어도 그 손님의 몫에 적는다 (후속 104)
             "count": h.get("count", 1), "how": h.get("how", ""), "by": h.get("by", ""),
             "sure": bool(h.get("sure"))} for h in result.get("held", [])]
    visits = [{"pid": v["person_id"], "start": round(v["start_ms"] + offset), "end": round(v["end_ms"] + offset),
               "removed": v["removed"], "added": v["added"], "detail": v.get("detail", ""),
               "slot_change": v.get("slot_change")} for v in log.visits]
    merges = {cam: [{"ms": round(log.ms(cam, mm.get("frame", 0)) + (offset if cam == "angle0" else 0)),
                     "from": mm["from"], "into": mm["into"], "sim": mm.get("similarity")}
                    for mm in log.merges[cam]] for cam in ("angle0", "angle1")}
    # 두 화면 짝을 바닥 위 거리로 맺는 설정(3차)이면 사람마다 발의 바닥 좌표를 싣고, 맺은 짝의 거리를 잰다
    on_floor = judge.detail_floor is not None and judge.config.position_mode == "floor"
    floor1 = floor0 = None
    if on_floor:
        def floor1(o):
            return judge.floor_point(judge.floor, o.bbox, getattr(o, "keypoints", None), m1["width"], m1["height"])

        def floor0(o):
            return judge.floor_point(judge.detail_floor, o.bbox, getattr(o, "keypoints", None),
                                     judge.detail_width, judge.detail_height)
    tracks = {"angle1": _tracks(log, "angle1", r1, floor1, _store_ids(log, judge, r1)),
              "angle0": _tracks(log, "angle0", r0, floor0)}
    if on_floor:
        _link_gaps(links, tracks, offset, judge.config.pair_tolerance_seconds * 1000.0)
    data = {
        "run": key, "pair": pair, "offset_ms": offset,
        "video": {"angle1": "/" + ref.relative_to(REPO).as_posix(), "angle0": "/" + video.relative_to(REPO).as_posix()},
        "truth": truth.get(pair, {}),
        "result": {k: result[k] for k in ("verdicts", "correct", "reasons", "people", "identities", "links",
                                          "payments", "cancels", "unowned_takes")},
        "zones": _zones(m1, m0, dual_eval.zones_dir(pair)),
        "tracks": tracks,
        "births": {"angle1": _births(log, "angle1"), "angle0": _births(log, "angle0")},
        "revivals": {"angle1": _revivals(log, "angle1"), "angle0": _revivals(log, "angle0")},
        "events": events, "actions": actions, "customers": customers, "payments": payments, "links": links,
        "takes0": takes0, "held": held, "visits": visits, "merges": merges,
        # 그 자리의 상품이 아닌 것이 놓였다고 본 것의 기록 (fusion.lane_kind_check · shelf_kind_check) — 기록만, 판정은 안 바뀐다
        "kind_finds": [{**a, "ms": round(a["ms"]), **({"confirmed_ms": round(a["confirmed_ms"])} if "confirmed_ms" in a else {})}
                       for a in getattr(judge, "kind_finds", [])],
        # 선반 물품 종류 검사 (fusion.shelf_kind_check, 후속 97) 가 등록한 자리 · 드러남으로 보고 판정하지 않은 것
        "shelf_kinds": ({"registered_ms": None if judge.kinds.registered_ms is None else round(judge.kinds.registered_ms),
                         "spots": [{"id": s.id, "expected": s.expected, "kind": s.kind, "wrong": s.wrong,
                                    "box": [round(v, 1) for v in s.box], "inherited": s.inherited}
                                   for s in judge.kinds.spots if s.expected is not None],
                         "episodes": [[round(ep.start_ms), None if ep.end_ms is None else round(ep.end_ms)] for ep in judge.kinds.episodes],
                         "reveals": [{"ms": round(r["ms"]), "expected": r["expected"], "seen": r["seen"]} for r in judge.kinds.reveals]}
                        if getattr(judge, "kinds", None) is not None else None),
        "swaps": [{**s, "ms": round(s["ms"]), "found_ms": round(s["found_ms"]), "seen_ms": round(s.get("seen_ms", s["ms"]))}
                  for s in judge.swaps],
        "asks": [{**a, "ms": round(a["ms"]), "gone_ms": round(a["gone_ms"])} for a in judge.asks],
        # 손님끼리 건넨 것 (fusion.handover) — 성립한 것만. 건넴 = 넘기는 순간을 선반 카메라가 본 것 (후속 98 · 100).
        # pass_checks = 카메라마다 본 넘기는 순간 전부 (매장 카메라만 본 것도), hand_checks = 자기 것이 아닌 상품을 든 순간마다 따져 본 것
        "handovers": [{"ms": round(h.ms), "giver": h.giver, "receiver": h.receiver, "name": h.name, "paid": h.paid, "direct": h.direct, "unseen": h.unseen}
                      for h in sorted(risk.book.handovers, key=lambda h: h.ms) if not h.void],
        "hand_checks": [{**c, "ms": round(c["ms"])} for c in judge.hand_checks],
        "pass_checks": [{**c, "start_ms": round(c["start_ms"]), "end_ms": round(c["end_ms"])} for c in getattr(judge, "pass_checks", [])],
        "confusion": {cam: [e.to_dict() for e in judge.watch[view].episodes]
                      for cam, view in (("angle1", "overview"), ("angle0", "detail"))},
        "shelf_events": result["shelf_events"],
        "shelf_items": _shelf_items(run_dir, pair, m0["width"], m0["height"], f0, offset, lambda f: log.ms("angle0", f)),
        "overview_items": _overview_items(run_dir, pair, lambda f: log.ms("angle1", f)),
        "slot_changes": [{"slot": r["slot"], "start": round(r["start_ms"] + offset), "end": round(r["end_ms"] + offset),
                          "ratio": r["ratio"], "direction": r["direction"]} for r in log.slot_changes],
    }
    if on_floor:
        data["floor"] = _floor_view(judge)
    return data, result


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", help="쌍 이름 (쉼표)")
    ap.add_argument("--runs", help="설정 key (쉼표)")
    args = ap.parse_args()
    base = AppConfig.load(ROOT / "config.yaml")
    table = SyncTable.load(dual_eval.RUN.labels / "sync.csv")
    band = dual_eval.load_band_map()
    truth = {r["pair"]: {"people": int(r["people"]), "expected": r["expected"], "notes": r["notes"], "set": r["set"]}
             for r in csv.DictReader(open(dual_eval.RUN.labels / "truth.csv", encoding="utf-8"))}
    only = set(args.only.split(",")) if args.only else None
    keys = set(args.runs.split(",")) if args.runs else None
    index_path = REVIEW / "data" / "index.json"
    index = json.loads(index_path.read_text(encoding="utf-8")) if index_path.exists() else {"summary": {}}
    for key, run_dir, opts, name, desc in RUNS:
        if keys and key not in keys:
            continue
        for pair in sync_pair.all_pairs():
            if only and pair not in only:
                continue
            s = export_pair(key, run_dir, opts, pair, base, table, band, truth)
            if s is not None:
                index["summary"].setdefault(key, {})[pair] = s
                print(f"{key:10s} {pair:6s} {','.join(s['verdicts']) or '(판정 없음)'}  손님 {s['people']}", flush=True)
    index["runs"] = [{"key": k, "dir": d, "name": n, "desc": ds} for k, _d, _o, n, ds in RUNS for d in [_d]]
    index["pairs"] = sync_pair.all_pairs()
    index["truth"] = truth
    index_path.parent.mkdir(parents=True, exist_ok=True)
    index_path.write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
    (REVIEW / "data" / "index.js").write_text("HE.index(" + json.dumps(index, ensure_ascii=False) + ");\n",
                                              encoding="utf-8")
    shutil.copyfile(ROOT / "scripts" / "review_viewer.html", REVIEW / "index.html")
    shutil.copyfile(ROOT / "scripts" / "review_cases.js", REVIEW / "cases.js")
    print(f"보기 페이지: {REVIEW / 'index.html'}  →  python scripts/review_serve.py")


if __name__ == "__main__":
    main()
