"""시연 다시 돌리기 스크립트 시험 (표준 라이브러리 + pytest). 서버 · ffmpeg 없이 돈다.

    python -m pytest deploy/tests
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import demo_feed  # noqa: E402
import demo_replay  # noqa: E402

SENSOR_ROW = {
    "recv": "2026-12-03T10:13:51.851+00:00", "sent": 1796292831.794, "run_id": "61d1ab02",
    "data": {"message_type": "EVENT", "event": "REMOVE", "lane_id": 1, "previous_count": 2, "current_count": 1,
             "pc_time": "2026-12-03T19:13:51.762+09:00", "change_start_time": "2026-12-03T19:13:48.162+09:00"},
}
PAYMENT_ROW = {
    "recv": "2026-12-03T10:14:03.880+00:00",
    "data": {"paid_at": "2026-12-03T19:14:03.776+09:00", "paid_at_epoch_ms": 1796292843776, "items": [{"qty": 1}]},
}
ORIGIN = demo_feed.epoch("2026-12-03T10:13:49.500+00:00")


def test_shift_moves_every_time_field_and_keeps_the_rest():
    row = demo_feed.shift_row(SENSOR_ROW, 100.0)
    assert row["sent"] == pytest.approx(1796292931.794)
    assert row["recv"] == "2026-12-03T10:15:31.851+00:00"
    assert row["data"]["pc_time"] == "2026-12-03T19:15:31.762+09:00"            # 시간대 표기 그대로
    assert row["data"]["change_start_time"] == "2026-12-03T19:15:28.162+09:00"  # 집기 시작 ~ 확정 간격(3.6초) 유지
    assert row["data"]["previous_count"] == 2 and row["run_id"] == "61d1ab02"
    assert SENSOR_ROW["sent"] == 1796292831.794                                  # 원본은 그대로


def test_shift_moves_payment_times():
    row = demo_feed.shift_row(PAYMENT_ROW, -60.5)
    assert row["data"]["paid_at_epoch_ms"] == 1796292843776 - 60500
    assert row["data"]["paid_at"] == "2026-12-03T19:13:03.276+09:00"


def test_row_time_is_what_detection_reads():
    assert demo_feed.row_time(SENSOR_ROW, demo_feed.SENSOR) == 1796292831.794
    assert demo_feed.row_time(SENSOR_ROW["data"], demo_feed.SENSOR) == pytest.approx(1796292831.762)   # 선반 원본은 pc_time
    assert demo_feed.row_time(PAYMENT_ROW, demo_feed.PAYMENT) == pytest.approx(1796292843.776)
    assert demo_feed.row_time({"data": {}}, demo_feed.PAYMENT) is None


def test_schedule_keeps_the_gap_from_the_first_frame():
    plan, skipped = demo_feed.schedule([SENSOR_ROW], demo_feed.SENSOR, ORIGIN, 5000.0)
    (due, kind, row), = plan
    assert due == pytest.approx(5000.0 + (1796292831.794 - ORIGIN)) and kind == demo_feed.SENSOR and skipped == 0
    assert row["sent"] == pytest.approx(due, abs=0.001)


def test_schedule_skips_rows_outside_the_video():
    early = dict(SENSOR_ROW, sent=ORIGIN - 5)
    late = dict(SENSOR_ROW, sent=ORIGIN + 500)
    plan, skipped = demo_feed.schedule([early, SENSOR_ROW, late, {"data": {}}], demo_feed.SENSOR, ORIGIN, 0.0, length_s=105)
    assert len(plan) == 1 and skipped == 3


def test_feed_writes_each_line_when_its_time_comes(tmp_path):
    now = [1000.0]
    slept = []

    def sleep(s):
        slept.append(s)
        now[0] += s

    plan = [(1003.0, demo_feed.PAYMENT, {"b": 2}), (1001.0, demo_feed.SENSOR, {"a": 1})]
    n = demo_feed.feed(plan, tmp_path, clock=lambda: now[0], sleep=sleep)
    assert n == 2 and now[0] >= 1003.0 and max(slept) <= 0.2
    sensor = next((tmp_path / "sensor").glob("*/events.jsonl"))
    payment = next((tmp_path / "payment").glob("*/payments.jsonl"))
    assert json.loads(sensor.read_text(encoding="utf-8")) == {"a": 1}
    assert payment.read_text(encoding="utf-8").endswith("\n")


def test_feed_stops_when_told(tmp_path):
    import threading
    stop = threading.Event()
    stop.set()
    assert demo_feed.feed([(9e12, demo_feed.SENSOR, {})], tmp_path, stop=stop) == 0
    assert not (tmp_path / "sensor").exists()


def test_mediamtx_log_must_show_both_cameras():
    one = "2026/12/04 01:00:00 INF [RTSP] [session a] is publishing to path 'cam1', 1 track (H264)\n"
    assert not demo_replay.published(one)
    assert demo_replay.published(one + one.replace("cam1", "cam2"))
    assert not demo_replay.published(one.replace("cam1", "cam1_ai") + one.replace("cam1", "cam2"))


def test_detection_is_ready_after_both_inputs_open():
    assert not demo_replay.ready("입력 angle1 (overview): rtsp://…\n")
    assert demo_replay.ready("입력 angle1 (overview): …\n입력 angle0 (detail): …\n")


def test_unsent_alerts_are_noticed():
    assert demo_replay.has_unsent("경보 전송       : http://x 로 6건 보냄 (실패 1건, 대기열 넘쳐 버림 0건) — 못 보냄 1건")
    assert not demo_replay.has_unsent("경보 전송       : http://x 로 7건 보냄")


def test_live_command_uses_the_demo_folders(tmp_path):
    cmd = demo_replay.live_command("py", Path("/t"), "100.64.0.1", "20261203-100200", tmp_path, False,
                                   "cuda:0", "http://100.64.0.1:8000", True, "demo_replay")
    text = " ".join(cmd)
    assert "--setup 20261203-100200" in text and "angle1=rtsp://100.64.0.1:8554/cam1" in text and "angle0=rtsp://100.64.0.1:8554/cam2" in text
    assert cmd[cmd.index("--sensor-dir") + 1] == str(tmp_path / "sensor")
    assert cmd[cmd.index("--payment-dir") + 1] == str(tmp_path / "payment")
    assert cmd[-1] == "--ai-stream" and "--alert-server" in cmd
    video = demo_replay.live_command("py", Path("/t"), "ip", "latest", tmp_path, True, "cpu", "", False, "o")
    assert "--sensor-dir" not in video and "--ai-stream" not in video and "--alert-server" not in video


def test_run_dir_is_only_wiped_when_it_is_ours(tmp_path):
    mine = tmp_path / "run"
    demo_replay.prepare_run_dir(mine)
    (mine / "old.log").write_text("x")
    demo_replay.prepare_run_dir(mine)
    assert not (mine / "old.log").exists() and (mine / demo_replay.MARK).exists()
    other = tmp_path / "relay"
    other.mkdir()
    (other / "events.jsonl").write_text("진짜 기록")
    with pytest.raises(demo_replay.Stop):
        demo_replay.prepare_run_dir(other)
    assert (other / "events.jsonl").exists()


def test_dry_run_shows_the_plan_without_touching_anything(tmp_path, capsys):
    cam = tmp_path / "c.mp4"
    cam.write_bytes(b"")
    sensor = tmp_path / "events.jsonl"
    sensor.write_text(json.dumps(SENSOR_ROW) + "\n", encoding="utf-8")
    code = demo_replay.main([str(cam), str(cam), "--setup", "latest", "--sensor", str(sensor),
                             "--origin", "2026-12-03T10:13:49.5+00:00", "--ip", "100.64.0.1",
                             "--run-dir", str(tmp_path / "run"), "--dry-run"])
    out = capsys.readouterr().out
    assert code == 0 and "--lead-sec 25 --tail-sec 8" in out and "sensor +2.3초" in out
    assert not (tmp_path / "run").exists()


def test_sensor_without_origin_is_refused(tmp_path, capsys):
    cam = tmp_path / "c.mp4"
    cam.write_bytes(b"")
    code = demo_replay.main([str(cam), str(cam), "--setup", "latest", "--sensor", str(cam), "--ip", "x", "--dry-run"])
    assert code == 2 and "--origin" in capsys.readouterr().out


def test_relative_paths_become_absolute_before_anything_runs(tmp_path, monkeypatch):
    """탐지는 tracking 폴더에서 돈다 — 상대 경로를 그대로 넘기면 기록을 쓰는 곳과 읽는 곳이 달라진다."""
    from types import SimpleNamespace
    monkeypatch.chdir(tmp_path)
    args = SimpleNamespace(cam1=Path("a.mp4"), cam2=Path("b.mp4"), sensor=None, payment=None,
                           run_dir=Path("demo/run"), tracking=Path("tracking"), mediamtx_log=Path("m.log"))
    demo_replay.absolute(args)
    assert args.run_dir == (tmp_path / "demo" / "run").resolve() and args.tracking.is_absolute() and args.sensor is None
    cmd = demo_replay.live_command("py", args.tracking, "ip", "latest", args.run_dir, False, "cpu", "", False, "o")
    assert Path(cmd[cmd.index("--sensor-dir") + 1]) == demo_feed.target(args.run_dir, demo_feed.SENSOR, 0).parents[1]


def test_children_run_in_their_own_session():
    """터미널의 Ctrl+C 가 탐지에 두 번 가지 않게 (부모가 한 번만 넘긴다)."""
    src = Path(demo_replay.__file__).read_text(encoding="utf-8")
    assert src.count("start_new_session=True") == 2
