#!/usr/bin/env python3
"""시연 다시 돌리기용 센서 · 결제 기록 넣기 (표준 라이브러리만).

녹화본을 다시 흘릴 때, 그날의 센서 · 결제 기록도 **영상과 같은 순서 · 간격으로** 다시 넣어 준다.
탐지(live_run.py)는 시작한 뒤 새로 붙은 줄만 읽고, 줄 안의 시각으로 판정하므로:

  - 줄 안의 시각을 '그날 시각 - 영상 첫 장면의 그날 시각(origin) + 지금 본 영상이 시작된 시각(video_start)' 으로 옮기고,
  - 옮긴 시각이 되었을 때 그 줄을 파일에 붙인다 (수신기가 받은 순간 적는 것과 같게).

쓰는 곳은 시연 전용 폴더다 — 진짜 수신 폴더(~/shelf_relay, ~/payment_relay)는 건드리지 않는다:
  <out>/sensor/<오늘>/events.jsonl      센서 (중계본 {"sent", "data": …} 또는 선반 원본)
  <out>/payment/<오늘>/payments.jsonl   결제 (수신본 {"data": …} 또는 원본)

    python demo_feed.py --sensor events.jsonl --payment payments.jsonl \\
        --origin 2026-12-03T10:13:49.5+00:00 --video-start 1796400000.0 --out ~/hawkeye/demo/run
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Iterable

SENSOR, PAYMENT = "sensor", "payment"
FILES = {SENSOR: "events.jsonl", PAYMENT: "payments.jsonl"}
ISO_KEYS = ("recv", "pc_time", "change_start_time", "paid_at", "sent_at")
"""시각 글자(ISO8601)가 든 칸 — 시간대 표기는 그대로 두고 값만 옮긴다."""


def parse_iso(text) -> datetime | None:
    try:
        return datetime.fromisoformat(str(text))
    except (TypeError, ValueError):
        return None


def epoch(text) -> float | None:
    """ISO 시각 → epoch 초. 시간대가 없으면 이 컴퓨터의 시간대 (탐지의 live_feeds._epoch 와 같다)."""
    t = parse_iso(text)
    return t.timestamp() if t is not None else None


def shift_iso(text, delta_s: float):
    """ISO 시각 글자를 delta 초 옮긴다 (시간대 · 밀리초 표기 유지). 읽을 수 없으면 그대로."""
    t = parse_iso(text)
    if t is None:
        return text
    return (t + timedelta(seconds=delta_s)).isoformat(timespec="milliseconds")


def _shift_fields(d: dict, delta_s: float) -> dict:
    out = dict(d)
    for k in ISO_KEYS:
        if isinstance(out.get(k), str):
            out[k] = shift_iso(out[k], delta_s)
    if isinstance(out.get("sent"), (int, float)) and not isinstance(out.get("sent"), bool):
        out["sent"] = round(out["sent"] + delta_s, 3)
    if isinstance(out.get("paid_at_epoch_ms"), (int, float)) and not isinstance(out.get("paid_at_epoch_ms"), bool):
        out["paid_at_epoch_ms"] = int(round(out["paid_at_epoch_ms"] + delta_s * 1000))
    return out


def shift_row(row: dict, delta_s: float) -> dict:
    """기록 한 줄의 모든 시각을 delta 초 옮긴 새 줄. 겉(수신기가 붙인 것)과 안(data)을 다 옮긴다."""
    out = _shift_fields(row, delta_s)
    if isinstance(out.get("data"), dict):
        out["data"] = _shift_fields(out["data"], delta_s)
    return out


def row_time(row: dict, kind: str) -> float | None:
    """그 줄이 일어난 시각 (epoch 초) — 탐지가 판정에 쓰는 것과 같은 칸."""
    data = row.get("data") if isinstance(row.get("data"), dict) else row
    if kind == PAYMENT:
        ms = data.get("paid_at_epoch_ms")
        if isinstance(ms, (int, float)) and not isinstance(ms, bool):
            return float(ms) / 1000.0
        return epoch(data.get("paid_at"))
    sent = row.get("sent")
    if isinstance(sent, (int, float)) and not isinstance(sent, bool):
        return float(sent)
    return epoch(data.get("pc_time"))


def read_rows(path: Path) -> list[dict]:
    rows = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def schedule(rows: Iterable[dict], kind: str, origin_s: float, video_start_s: float,
             length_s: float | None = None) -> tuple[list[tuple[float, str, dict]], int]:
    """(넣을 시각, 종류, 옮긴 줄) 목록(시각순)과 건너뛴 줄 수.

    건너뛰는 것: 시각을 못 읽는 줄, 영상 첫 장면보다 앞선 줄, (length_s 를 주면) 영상이 끝난 뒤의 줄."""
    delta = video_start_s - origin_s
    out, skipped = [], 0
    for row in rows:
        at = row_time(row, kind)
        if at is None or at < origin_s or (length_s is not None and at > origin_s + length_s):
            skipped += 1
            continue
        out.append((at + delta, kind, shift_row(row, delta)))
    out.sort(key=lambda x: x[0])
    return out, skipped


def target(out_dir: Path, kind: str, at_s: float) -> Path:
    """그 줄을 붙일 파일. 날짜 폴더는 이 컴퓨터의 날짜 — 탐지는 어제 · 오늘 · 내일 폴더를 다 본다."""
    return Path(out_dir) / kind / datetime.fromtimestamp(at_s).strftime("%Y-%m-%d") / FILES[kind]


def feed(plan: list[tuple[float, str, dict]], out_dir: Path, clock: Callable[[], float] = time.time,
         sleep: Callable[[float], None] = time.sleep, stop: threading.Event | None = None,
         log: Callable[[str], None] = lambda s: None) -> int:
    """계획한 줄을 제때 파일에 붙인다. 붙인 줄 수를 돌려준다. stop 이 서면 그만둔다."""
    written = 0
    for due, kind, row in sorted(plan, key=lambda x: x[0]):
        while True:
            if stop is not None and stop.is_set():
                return written
            wait = due - clock()
            if wait <= 0:
                break
            sleep(min(wait, 0.2))
        path = target(out_dir, kind, due)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:      # 한 줄을 한 번에 — 탐지는 줄바꿈까지 쓰인 줄만 읽는다
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        written += 1
        log(f"[feed] {kind} 한 줄 넣음 (늦음 {clock() - due:+.2f}초)")
    return written


def plan_from_files(sensor: Path | None, payment: Path | None, origin_s: float, video_start_s: float,
                    length_s: float | None = None) -> tuple[list[tuple[float, str, dict]], dict[str, int]]:
    plan: list[tuple[float, str, dict]] = []
    skipped: dict[str, int] = {}
    for kind, path in ((SENSOR, sensor), (PAYMENT, payment)):
        if path is None:
            continue
        part, skipped[kind] = schedule(read_rows(path), kind, origin_s, video_start_s, length_s)
        plan += part
    plan.sort(key=lambda x: x[0])
    return plan, skipped


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="녹화본을 다시 흘릴 때 그날의 센서 · 결제 기록을 제때 다시 넣는다")
    ap.add_argument("--sensor", type=Path, help="그날의 센서 기록 (jsonl)")
    ap.add_argument("--payment", type=Path, help="그날의 결제 기록 (jsonl)")
    ap.add_argument("--origin", required=True, help="영상 첫 장면의 그날 시각 (ISO8601, 시간대 포함)")
    ap.add_argument("--video-start", type=float, required=True, help="지금 본 영상이 시작되는 시각 (epoch 초)")
    ap.add_argument("--length", type=float, help="영상 길이(초) — 그 뒤의 기록은 넣지 않는다")
    ap.add_argument("--out", type=Path, required=True, help="시연 전용 폴더 (sensor/ · payment/ 가 생긴다)")
    args = ap.parse_args(argv)
    origin = epoch(args.origin)
    if origin is None:
        ap.error(f"--origin 을 읽을 수 없다: {args.origin}")
    plan, skipped = plan_from_files(args.sensor, args.payment, origin, args.video_start, args.length)
    print(f"[feed] 넣을 줄 {len(plan)}건 (건너뜀 {skipped})", flush=True)
    n = feed(plan, args.out, log=lambda s: print(s, flush=True))
    print(f"[feed] 끝 — {n}건 넣음", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
