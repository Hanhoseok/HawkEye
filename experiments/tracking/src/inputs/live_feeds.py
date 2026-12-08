"""서버에 쌓이는 센서 · 결제 기록을 들어오는 대로 읽는다 (limitations F-7, 후속 87).

팀 서버에는 두 수신기가 기록을 파일로 남긴다 (판정 프로그램도 같은 서버에서 돈다):

    센서  experiments/arduino/python/tools/relay_server.py        <폴더>/<날짜>/events.jsonl
    결제  experiments/phone-scan-checkout/tools/payment_receiver.py  <폴더>/<결제 날짜>/payments.jsonl

여기서는 그 파일의 **새로 붙은 줄**만 읽어 판정이 쓰는 모양으로 바꾼다 — 센서는 SensorEvent, 결제는 PaymentEvent.
네트워크는 쓰지 않는다 (수신기가 이미 받았다).

시각 맞추기. 판정의 시각은 '실시간 카메라 공통 0점(LiveSource.start_s) 이후 ms' 다. 기록의 시각은 벽시계다.
    판정 시각 = 기록의 벽시계 시각 - 0점 + delay_s
delay_s 는 '영상이 서버에 닿기까지의 늦음 + 기기 시계 차이'다 (영상 속 그 순간은 벽시계보다 늦게 도착한다).
**재지 않은 값이다** — 기본 0. 서버에서 돌려 보고 정한다.

센서 기록의 시각은 중계본의 `sent`(노트북이 보낸 순간, epoch 초)를 먼저 쓴다 — 확정하자마자 보내므로 확정 시각과 같고,
시간대 표기에 기대지 않는다. 없으면 `pc_time`. 변화가 시작된 시각은 `pc_time - change_start_time` 만큼 그 앞이다.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from ..fusion.shelf_events import SensorEvent
from ..risk.payments import PaymentEvent


def _epoch(text) -> float | None:
    """ISO 시각 글자 → epoch 초. 시간대가 없으면 이 컴퓨터의 시간대로 본다."""
    try:
        return datetime.fromisoformat(str(text)).timestamp()
    except (TypeError, ValueError):
        return None


class JsonlTail:
    """한 줄에 JSON 하나인 파일의 새로 붙은 줄만 읽는다.

    path 가 파일이면 그 파일, 폴더면 <path>/<날짜>/<name> 의 어제 · 오늘 · 내일 폴더 (이 컴퓨터 시계 기준).
    세 날짜를 다 보는 까닭: 결제 수신기는 **결제한 노트북의 날짜**로 폴더를 만든다 (paid_at 앞 10글자) —
    서버와 노트북의 시간대가 다르면 서버의 '오늘' 폴더가 아니다. 자정을 넘길 때 어제 파일의 남은 줄도 이걸로 읽는다.
    start() 를 부른 때까지 쌓인 것은 건너뛴다. 줄이 끝까지 안 쓰인 것(줄바꿈 없음)은 다음에 읽는다."""

    def __init__(self, path: str | Path, name: str | None = None, clock: Callable[[], float] = time.time) -> None:
        self.path, self.name, self.clock = Path(path).expanduser(), name, clock
        self._pos: dict[Path, int] = {}

    def _files(self) -> list[Path]:
        if self.name is None or self.path.is_file():
            return [self.path]
        now = datetime.fromtimestamp(self.clock())
        return [self.path / (now + timedelta(days=d)).strftime("%Y-%m-%d") / self.name for d in (-1, 0, 1)]

    def start(self, from_start: bool = False) -> None:
        for f in self._files():
            self._pos[f] = 0 if from_start or not f.exists() else f.stat().st_size

    def poll(self) -> list[dict]:
        out = []
        for f in self._files():
            if not f.exists():
                continue
            pos, size = self._pos.get(f, 0), f.stat().st_size
            if size < pos:   # 파일을 새로 만들었다
                pos = 0
            if size == pos:
                continue
            with f.open("rb") as h:
                h.seek(pos)
                data = h.read()
            end = data.rfind(b"\n")
            if end < 0:
                continue
            self._pos[f] = pos + end + 1
            for raw in data[:end].split(b"\n"):
                try:
                    row = json.loads(raw.decode("utf-8"))
                except ValueError:
                    continue
                if isinstance(row, dict):
                    out.append(row)
        return out


def sensor_event(row: dict, start_s: float, delay_s: float = 0.0,
                 lanes: tuple[str, ...] | None = None, last: dict[str, int] | None = None) -> SensorEvent | None:
    """센서 기록 한 줄 → SensorEvent (개수 단위). 중계본({"sent", "data": …})과 shelf_monitor 원본을 다 받는다.
    ADD · REMOVE 만 (RESYNC 는 개수 변화 0 — 녹화본 판정 shoot3_eval.load_sensor 와 같다).

    last (레인 → 앞 기록의 뒤 개수) 를 주면 기록을 이어 읽는다 (후속 96, 녹화본과 같은 규칙): 이 기록의 앞 개수가 그 레인 앞 기록의
    뒤 개수와 다르면 개수 변화 = 이 기록의 뒤 개수 − 앞 기록의 뒤 개수. 방향이 뒤집히거나 0 이 되면 적힌 그대로. last 는 판정에 안 넣는
    줄(RESYNC · 안 쓰는 레인)도 따라간다."""
    data = row.get("data") if isinstance(row.get("data"), dict) else row
    if data.get("message_type") != "EVENT":
        return None
    prev = None
    if last is not None and data.get("lane_id") is not None and data.get("current_count") is not None:
        prev = last.get(f"L{data['lane_id']}")
        last[f"L{data['lane_id']}"] = int(data["current_count"])
    if data.get("event") not in ("ADD", "REMOVE"):
        return None
    if data.get("previous_count") is None or data.get("current_count") is None or data.get("lane_id") is None:
        return None
    lane = f"L{data['lane_id']}"
    if lanes and lane not in lanes:
        return None
    delta = int(data["current_count"]) - int(data["previous_count"])
    if prev is not None and int(data["previous_count"]) != prev:
        fixed = int(data["current_count"]) - prev
        if fixed * delta > 0:
            delta = fixed
    logged = _epoch(data.get("pc_time"))
    sent = row.get("sent") if isinstance(row.get("sent"), (int, float)) else None
    at = sent if sent is not None else logged
    if at is None:
        return None
    started = _epoch(data.get("change_start_time")) if data.get("change_start_time") else None
    start_ms = None
    if started is not None and logged is not None:
        start_ms = (at - max(0.0, logged - started) - start_s + delay_s) * 1000.0
    return SensorEvent((at - start_s + delay_s) * 1000.0, lane,
                       float(delta), 1.0,
                       unit="count", start_ms=start_ms)


def payment_event(row: dict, start_s: float, delay_s: float = 0.0) -> PaymentEvent | None:
    """결제 기록 한 줄 → PaymentEvent (품목 수 = 수량의 합). 수신기 모양({"data": 결제 원본})과 원본을 다 받는다."""
    data = row.get("data") if isinstance(row.get("data"), dict) else row
    at = data.get("paid_at_epoch_ms")
    at = float(at) / 1000.0 if isinstance(at, (int, float)) else _epoch(data.get("paid_at"))
    if at is None:
        return None
    try:
        items = sum(int(it.get("qty") or 0) for it in data.get("items") or [])
    except (TypeError, ValueError, AttributeError):
        return None
    if items <= 0:
        return None
    return PaymentEvent(time_sec=at - start_s + delay_s, items=items)


class LiveSensorFeed:
    """서버 센서 기록 → 판정. 파이프라인이 start(0점) 를 부르고, 장면마다 poll() 로 새 기록을 가져간다."""

    def __init__(self, tail: JsonlTail, delay_s: float = 0.0, lanes: tuple[str, ...] | None = None) -> None:
        self.tail, self.delay_s, self.lanes = tail, delay_s, lanes
        self.start_s = 0.0
        self.seen = 0
        self.last: dict[str, int] = {}     # 레인 → 앞 기록의 뒤 개수 (기록을 이어 읽는 데 쓴다)

    def start(self, start_s: float) -> None:
        self.start_s = start_s
        self.last = {}
        self.tail.start()

    def poll(self) -> list[SensorEvent]:
        out = []
        for row in self.tail.poll():
            e = sensor_event(row, self.start_s, self.delay_s, self.lanes, self.last)
            if e is not None and e.time_ms >= 0.0:
                out.append(e)
        self.seen += len(out)
        return out


class LivePaymentFeed:
    """서버 결제 기록 → 판정. PaymentFeed 와 같은 모양 (due · reset · len) 이라 RiskEngine 에 그대로 넣는다."""

    def __init__(self, tail: JsonlTail, delay_s: float = 0.0) -> None:
        self.tail, self.delay_s = tail, delay_s
        self.start_s = 0.0
        self._pending: list[PaymentEvent] = []
        self.seen = 0

    def start(self, start_s: float) -> None:
        self.start_s = start_s
        self.tail.start()

    def reset(self) -> None:
        """RiskEngine.reset 이 부른다 — 들어온 결제는 버리지 않는다."""

    def __len__(self) -> int:
        return self.seen

    def due(self, now_ms: float) -> list[PaymentEvent]:
        for row in self.tail.poll():
            e = payment_event(row, self.start_s, self.delay_s)
            if e is not None and e.time_sec >= 0.0:
                self._pending.append(e)
                self.seen += 1
        self._pending.sort(key=lambda e: e.time_sec)
        out = [e for e in self._pending if e.time_sec * 1000.0 <= now_ms]
        self._pending = self._pending[len(out):]
        return out
