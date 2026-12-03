"""서버에 쌓이는 센서 · 결제 기록을 들어오는 대로 읽기 (src/inputs/live_feeds, 후속 87)."""

from __future__ import annotations

import json
from datetime import datetime

from src.inputs.live_feeds import JsonlTail, LivePaymentFeed, LiveSensorFeed, payment_event, sensor_event

START = 1_700_000_000.0   # 실시간 공통 0점 (epoch 초)


def iso(t: float) -> str:
    return datetime.fromtimestamp(t).isoformat(timespec="milliseconds")


def sensor_row(at: float, event="REMOVE", lane=1, before=2, after=1, started: float | None = None) -> dict:
    data = {"message_type": "EVENT", "event": event, "lane_id": lane, "previous_count": before,
            "current_count": after, "pc_time": iso(at)}
    if started is not None:
        data["change_start_time"] = iso(started)
    return {"recv": at + 0.01, "sent": at, "run_id": "r", "rseq": 1, "data": data}


def payment_row(at: float, qty=(1, 2)) -> dict:
    return {"recv": at, "src": "x", "key": "d:o",
            "data": {"v": 1, "device_id": "d", "order_id": "o", "paid_at": iso(at), "paid_at_epoch_ms": round(at * 1000),
                     "items": [{"barcode": "1", "name": "n", "price": 1000, "qty": q} for q in qty]}}


def add(path, *rows, end="\n"):
    with path.open("a", encoding="utf-8") as f:
        f.write("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + end)


# ---------------------------------------------------------------- 파일 꼬리 읽기

def test_tail_skips_old_lines_and_reads_new(tmp_path):
    path = tmp_path / "events.jsonl"
    add(path, {"n": 1})
    tail = JsonlTail(path)
    tail.start()
    assert tail.poll() == []           # 시작 전에 쌓인 것은 건너뛴다
    add(path, {"n": 2}, {"n": 3})
    assert [r["n"] for r in tail.poll()] == [2, 3]
    assert tail.poll() == []


def test_tail_waits_for_unfinished_line(tmp_path):
    path = tmp_path / "events.jsonl"
    path.write_text("", encoding="utf-8")
    tail = JsonlTail(path)
    tail.start()
    with path.open("a", encoding="utf-8") as f:
        f.write('{"n": 1}\n{"n": 2')   # 둘째 줄은 아직 덜 쓰였다
    assert [r["n"] for r in tail.poll()] == [1]
    with path.open("a", encoding="utf-8") as f:
        f.write('2}\n')
    assert [r["n"] for r in tail.poll()] == [22]


def test_tail_file_made_after_start_and_bad_lines(tmp_path):
    path = tmp_path / "events.jsonl"
    tail = JsonlTail(path)
    tail.start()                       # 아직 파일이 없다
    assert tail.poll() == []
    path.write_text('{"n": 1}\n깨진 줄\n[1, 2]\n{"n": 2}\n', encoding="utf-8")
    assert [r["n"] for r in tail.poll()] == [1, 2]


def test_tail_date_folder_and_midnight(tmp_path):
    now = {"t": datetime(2026, 12, 2, 23, 59, 50).timestamp()}
    tail = JsonlTail(tmp_path, "events.jsonl", clock=lambda: now["t"])
    (tmp_path / "2026-12-02").mkdir()
    add(tmp_path / "2026-12-02" / "events.jsonl", {"n": 0})
    tail.start()
    add(tmp_path / "2026-12-02" / "events.jsonl", {"n": 1})
    assert [r["n"] for r in tail.poll()] == [1]
    now["t"] += 20                     # 자정을 넘겼다 — 새 날짜 폴더, 어제 파일의 남은 줄도 읽는다
    (tmp_path / "2026-12-03").mkdir()
    add(tmp_path / "2026-12-02" / "events.jsonl", {"n": 2})
    add(tmp_path / "2026-12-03" / "events.jsonl", {"n": 3})
    assert [r["n"] for r in tail.poll()] == [2, 3]


def test_tail_reads_next_day_folder_of_another_timezone(tmp_path):
    """결제 수신기는 결제한 노트북의 날짜로 폴더를 만든다 — 서버 시계로는 아직 어제(또는 이미 내일)일 수 있다."""
    now = datetime(2026, 12, 2, 23, 0, 0).timestamp()          # 서버 시계 (예: UTC) — 노트북(한국)은 12-03 08:00
    tail = JsonlTail(tmp_path, "payments.jsonl", clock=lambda: now)
    tail.start()
    (tmp_path / "2026-12-03").mkdir()
    add(tmp_path / "2026-12-03" / "payments.jsonl", {"n": 1})
    (tmp_path / "2026-12-01").mkdir()
    add(tmp_path / "2026-12-01" / "payments.jsonl", {"n": 2})
    assert sorted(r["n"] for r in tail.poll()) == [1, 2]


def test_tail_file_made_anew(tmp_path):
    path = tmp_path / "events.jsonl"
    add(path, {"n": 1}, {"n": 2})
    tail = JsonlTail(path)
    tail.start()
    path.write_text('{"n": 9}\n', encoding="utf-8")   # 더 짧게 새로 만들었다
    assert [r["n"] for r in tail.poll()] == [9]


# ---------------------------------------------------------------- 센서

def test_sensor_event_time_lane_and_count():
    e = sensor_event(sensor_row(START + 12.0, "REMOVE", lane=1, before=2, after=1), START)
    assert (round(e.time_ms), e.slot, e.delta_g, e.unit, e.start_ms) == (12000, "L1", -1.0, "count", None)
    e = sensor_event(sensor_row(START + 5.0, "ADD", lane=2, before=1, after=3), START)
    assert (e.slot, e.delta_g) == ("L2", 2.0)


def test_sensor_event_change_start_and_delay():
    e = sensor_event(sensor_row(START + 12.0, started=START + 10.5), START, delay_s=0.4)
    assert round(e.time_ms) == 12400 and round(e.start_ms) == 10900
    assert round(e.at_ms) == 10900     # 변화가 시작된 시각이 있으면 그 시각으로 방문에 묶는다


def test_sensor_event_uses_pc_time_without_sent():
    row = sensor_row(START + 7.0)
    del row["sent"]
    assert round(sensor_event(row, START).time_ms) == 7000
    assert round(sensor_event(row["data"], START).time_ms) == 7000   # 중계 전 원본 모양


def test_sensor_event_skips_resync_other_lanes_and_status():
    assert sensor_event(sensor_row(START + 1, "RESYNC", before=2, after=2), START) is None
    assert sensor_event(sensor_row(START + 1, lane=3), START, lanes=("L1", "L2")) is None
    assert sensor_event({"sent": START, "data": {"message_type": "STATUS"}}, START) is None
    assert sensor_event({"sent": START, "data": {"message_type": "EVENT", "event": "REMOVE", "lane_id": 1}}, START) is None


def test_live_sensor_feed_reads_only_after_start(tmp_path):
    path = tmp_path / "events.jsonl"
    add(path, sensor_row(START - 30.0))             # 시작 전에 쌓인 줄
    feed = LiveSensorFeed(JsonlTail(path), lanes=("L1", "L2"))
    feed.start(START)
    add(path, sensor_row(START - 1.0), sensor_row(START + 3.0), sensor_row(START + 4.0, lane=3))
    got = feed.poll()
    assert [(round(e.time_ms), e.slot) for e in got] == [(3000, "L1")]   # 0점보다 앞선 것 · 안 믿는 레인은 뺀다
    assert feed.seen == 1 and feed.poll() == []


# ---------------------------------------------------------------- 결제

def test_payment_event_time_and_items():
    e = payment_event(payment_row(START + 21.5, qty=(1, 2)), START)
    assert (round(e.time_sec, 2), e.items, e.person_id) == (21.5, 3, None)
    assert round(payment_event(payment_row(START + 21.5), START, delay_s=1.0).time_sec, 2) == 22.5


def test_payment_event_falls_back_to_paid_at_and_skips_empty():
    row = payment_row(START + 8.0)
    del row["data"]["paid_at_epoch_ms"]
    assert round(payment_event(row, START).time_sec, 2) == 8.0
    assert payment_event({"data": {"paid_at_epoch_ms": START * 1000, "items": []}}, START) is None
    assert payment_event({"data": {"items": [{"qty": 1}]}}, START) is None


def test_live_payment_feed_due_like_payment_feed(tmp_path):
    path = tmp_path / "payments.jsonl"
    feed = LivePaymentFeed(JsonlTail(path))
    feed.start(START)
    assert feed.due(5000.0) == [] and len(feed) == 0
    add(path, payment_row(START + 9.0, qty=(2,)), payment_row(START + 6.0, qty=(1,)))
    assert [(e.time_sec, e.items) for e in feed.due(7000.0)] == [(6.0, 1)]   # 시각이 된 것만, 시각 순으로
    feed.reset()                                                           # RiskEngine.reset — 들어온 것을 버리지 않는다
    assert [(e.time_sec, e.items) for e in feed.due(10000.0)] == [(9.0, 2)]
    assert feed.due(20000.0) == [] and len(feed) == 2


def test_risk_engine_keeps_live_feed_that_starts_empty(tmp_path):
    """처음에 0건인 실시간 결제 기록을 RiskEngine 이 빈 기록으로 바꿔 끼우지 않는다 (len 0 = 거짓으로 읽히던 문제)."""
    from src.core.config import RiskConfig
    from src.risk.engine import RiskEngine
    from src.zones.zone_map import ZoneMap

    feed = LivePaymentFeed(JsonlTail(tmp_path / "payments.jsonl"))
    assert len(feed) == 0
    assert RiskEngine(RiskConfig(), ZoneMap([]), feed).payments is feed
