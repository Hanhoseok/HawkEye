"""환경변수로 서버 설정 읽기."""

import logging
from pathlib import Path

from hawkeye_server.__main__ import parse_publish, parse_streams, settings_from_env


def test_parse_streams_reads_camera_url_pairs():
    assert parse_streams("cam1=rtsp://10.0.0.2:8554/cam1, cam2=rtsp://10.0.0.2:8554/cam2") == [
        {"camera_id": "cam1", "url": "rtsp://10.0.0.2:8554/cam1"},
        {"camera_id": "cam2", "url": "rtsp://10.0.0.2:8554/cam2"},
    ]


def test_parse_streams_empty_is_no_streams():
    assert parse_streams("") == []


def test_settings_from_env_defaults_to_local_data_dir():
    s = settings_from_env({})
    assert (s.db_path, s.snapshot_dir, s.api_key, s.streams) == (
        Path("data/hawkeye.db"), Path("data/snapshots"), None, [])


def test_settings_from_env_reads_values():
    s = settings_from_env({
        "HAWKEYE_DB": "x/a.db", "HAWKEYE_SNAPSHOTS": "x/snap", "HAWKEYE_API_KEY": "k",
        "HAWKEYE_STREAMS": "cam1=rtsp://h/cam1",
    })
    assert (s.db_path, s.snapshot_dir, s.api_key) == (Path("x/a.db"), Path("x/snap"), "k")
    assert s.streams == [{"camera_id": "cam1", "url": "rtsp://h/cam1"}]


def test_settings_from_env_reads_recordings_and_ai_streams():
    s = settings_from_env({
        "HAWKEYE_STREAMS": "cam1=rtsp://h/cam1,cam2=rtsp://h/cam2",
        "HAWKEYE_AI_STREAMS": "cam1=rtsp://h/cam1_ai",
        "HAWKEYE_PLAYBACK_URL": "http://127.0.0.1:9996",
        "HAWKEYE_CLIPS": "x/clips", "HAWKEYE_RECORDINGS": "x/rec", "HAWKEYE_MIN_FREE_GB": "50",
    })
    assert s.streams == [{"camera_id": "cam1", "url": "rtsp://h/cam1", "ai_url": "rtsp://h/cam1_ai"},
                         {"camera_id": "cam2", "url": "rtsp://h/cam2"}]
    assert (s.playback_url, s.clips_dir, s.disk_path, s.min_free_gb) == (
        "http://127.0.0.1:9996", Path("x/clips"), Path("x/rec"), 50.0)


def test_recordings_off_by_default():
    s = settings_from_env({})
    assert (s.playback_url, s.disk_path) == (None, None)


# --- 촬영 탭 송출 주소 (HAWKEYE_PUBLISH_STREAMS) ---

PUB1 = "srt://100.64.0.1:8890?streamid=publish:cam1:pubuser:PubSecret123"
PUB2 = "srt://100.64.0.1:8890?streamid=publish:cam2:pubuser:PubSecret123"


def test_parse_publish_reads_camera_srt_pairs():
    assert parse_publish(f"cam1={PUB1}, cam2={PUB2}") == [
        {"camera_id": "cam1", "url": PUB1}, {"camera_id": "cam2", "url": PUB2}]


def test_parse_publish_empty_is_no_targets():
    assert parse_publish("") == []
    assert parse_publish(" , ") == []


def test_parse_publish_keeps_any_number_of_cameras():
    value = ",".join(f"cam{i}=srt://100.64.0.1:8890?streamid=publish:cam{i}:u:p" for i in range(1, 6))
    assert [t["camera_id"] for t in parse_publish(value)] == ["cam1", "cam2", "cam3", "cam4", "cam5"]


def test_parse_publish_skips_broken_items_and_keeps_the_good_ones(caplog):
    value = ",".join([
        "broken",                                  # '=' 없음 — parse_streams 는 여기서 ValueError
        f"cam1={PUB1}",
        "=srt://100.64.0.1:8890",                  # 카메라 이름 없음
        "front=srt://100.64.0.1:8890",             # 카메라 이름 형식이 아님
        "cam3=rtsp://100.64.0.1:8554/cam3",        # srt 가 아님
        "cam4=srt://100.64.0.1",                   # 포트 없음
        "cam5=srt://:8890",                        # 호스트 없음
        "cam6=srt://100.64.0.1:port",              # 포트가 숫자가 아님
        "cam7=",                                   # 주소 없음
        f"cam2={PUB2}",
    ])
    with caplog.at_level(logging.WARNING):
        got = parse_publish(value)
    assert got == [{"camera_id": "cam1", "url": PUB1}, {"camera_id": "cam2", "url": PUB2}]
    assert len(caplog.records) == 8


def test_parse_publish_keeps_the_first_of_a_repeated_camera(caplog):
    with caplog.at_level(logging.WARNING):
        got = parse_publish(f"cam1={PUB1},cam1=srt://100.64.0.9:8890")
    assert got == [{"camera_id": "cam1", "url": PUB1}]
    assert len(caplog.records) == 1


def test_parse_publish_warnings_never_show_the_address_or_password(caplog):
    with caplog.at_level(logging.WARNING):
        parse_publish("cam9=rtsp://pubuser:PubSecret123@100.64.0.1:8554/x,"
                      "srt://100.64.0.1:8890?streamid=publish:cam1:pubuser:PubSecret123,"
                      f"cam1={PUB1},cam1={PUB2}")
    assert len(caplog.records) == 3
    for word in ("PubSecret123", "pubuser", "100.64.0.1", "srt://", "rtsp://", "streamid"):
        assert word not in caplog.text


def test_settings_from_env_reads_publish_targets():
    s = settings_from_env({"HAWKEYE_PUBLISH_STREAMS": f"cam1={PUB1},cam2={PUB2}"})
    assert s.publish == [{"camera_id": "cam1", "url": PUB1}, {"camera_id": "cam2", "url": PUB2}]
    assert settings_from_env({}).publish == []


def test_settings_from_env_survives_a_broken_publish_setting():
    s = settings_from_env({"HAWKEYE_API_KEY": "k", "HAWKEYE_PUBLISH_STREAMS": f"oops,cam1={PUB1}",
                           "HAWKEYE_STREAMS": "cam1=rtsp://h/cam1"})
    assert s.publish == [{"camera_id": "cam1", "url": PUB1}]        # 경보 서버는 뜨고 맞는 항목은 남는다
    assert s.streams == [{"camera_id": "cam1", "url": "rtsp://h/cam1"}]
