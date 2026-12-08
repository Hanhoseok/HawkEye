#!/usr/bin/env python3
"""시연 다시 돌리기 — 녹화해 둔 두 카메라 영상을 다시 흘리고 탐지를 같이 돌린다 (서버에서, 표준 라이브러리만).

촬영 없이 그날 시연을 다시 본다: 관리자 앱에는 폰이 실시간으로 송출할 때와 똑같이 라이브 · 경보 · AI 화면이 나온다.

    python deploy/demo_replay.py cam1.mp4 cam2.mp4 --setup 20261203-100200 \\
        --sensor events.jsonl --origin 2026-12-03T10:13:49.5+00:00

차례 (하나라도 어긋나면 전부 멈춘다):
  1. cam1 · cam2 에 이미 송출이 있거나 탐지(live_run.py)가 돌고 있으면 시작하지 않는다 — 폰 송출 · 진행 중인 탐지를 건드리지 않는다.
  2. relay/replay-server.sh --lead-sec L --tail-sec T 로 흘린다. 처음 L초는 첫 장면을 멈춰 보낸다 (탐지가 모델을 올릴 시간).
  3. 중계기 기록에 두 경로가 열린 줄이 나온 시각 P 를 잰다. **본 영상 시작 = P + L** — 센서 · 결제 기록의 기준이다.
  4. 탐지를 띄운다 (그날 저장한 매장 세팅, 시연 전용 센서 · 결제 폴더, 경보 서버, AI 화면).
     본 영상 시작 2초 전까지 탐지가 두 입력을 열지 못하면 멈춘다 (--lead-sec 를 늘린다).
  5. 그날의 센서 · 결제 기록을 영상과 같은 간격으로 넣는다 (demo_feed.py).
  6. 흘리기가 끝나면 탐지에 Ctrl+C 신호(SIGINT)를 보낸다 — 탐지가 마지막 판정과 경보 전송을 마치고 끝난다.
     90초 안에 안 끝나거나, 못 보낸 경보가 있으면 실패(종료 코드 1)로 알린다.

--video-only 는 센서 · 결제 없이 영상만으로 판정한다 (그날 판정과 다를 수 있다).
송출 계정은 replay-server.sh 가 deploy/.env (HAWKEYE_ENV) 에서 읽고, 경보 서버 키는 환경변수 HAWKEYE_API_KEY 로 준다.
"""

from __future__ import annotations

import argparse
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import demo_feed  # noqa: E402

MARK = ".demo-run"
"""시연 전용 폴더 표시 — 이 파일이 있는 폴더만 비우고 다시 만든다."""
READY_LINES = ("입력 angle1", "입력 angle0")
CAMERAS = ("cam1", "cam2")


def say(text: str) -> None:
    print(f"[demo] {text}", flush=True)


class Stop(Exception):
    """시연을 멈춰야 하는 까닭."""


# ---------------------------------------------------------------- 계산 (시험하는 부분)

def published(log_text: str, cameras=CAMERAS) -> bool:
    """중계기 기록(새로 붙은 부분)에 모든 카메라의 '송출 시작' 줄이 있는가."""
    return all(f"is publishing to path '{c}'" in log_text for c in cameras)


def ready(log_text: str) -> bool:
    """탐지 기록에 두 입력을 연 줄이 다 나왔는가."""
    return all(line in log_text for line in READY_LINES)


def has_unsent(log_text: str) -> bool:
    """탐지의 끝 요약에 못 보낸 경보가 있는가 (제한 시간 초과 · 재시도 포기 · 서버 거절)."""
    return "못 보냄" in log_text


def prepare_run_dir(run_dir: Path) -> None:
    """시연 전용 폴더를 비워 새로 만든다. 표시 파일이 없는 기존 폴더는 건드리지 않는다."""
    run_dir = Path(run_dir)
    if run_dir.exists():
        if not (run_dir / MARK).exists():
            if any(run_dir.iterdir()):
                raise Stop(f"{run_dir} 는 시연 전용 폴더가 아니다 ({MARK} 표시가 없다) — 빈 폴더나 새 이름을 준다")
        else:
            shutil.rmtree(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / MARK).write_text("deploy/demo_replay.py 가 만든 폴더 — 돌릴 때마다 비운다\n", encoding="utf-8")


def replay_command(replay_script: Path, cam1: Path, cam2: Path, lead: float, tail: float) -> list[str]:
    return ["bash", str(replay_script), str(cam1), str(cam2), "--lead-sec", f"{lead:g}", "--tail-sec", f"{tail:g}"]


def live_command(python: str, tracking: Path, ip: str, setup: str, run_dir: Path, video_only: bool,
                 device: str, alert_server: str, ai: bool, out: str) -> list[str]:
    cmd = [python, str(Path(tracking) / "scripts" / "live_run.py"), "--setup", setup,
           "--camera", f"angle1=rtsp://{ip}:8554/cam1", "--camera", f"angle0=rtsp://{ip}:8554/cam2",
           "--device", device, "--out", out]
    if alert_server:
        cmd += ["--alert-server", alert_server]
    if not video_only:
        cmd += ["--sensor-dir", str(Path(run_dir) / demo_feed.SENSOR), "--payment-dir", str(Path(run_dir) / demo_feed.PAYMENT)]
    if ai:
        cmd += ["--ai-stream"]
    return cmd


# ---------------------------------------------------------------- 실행

def tailscale_ip() -> str:
    ip = os.environ.get("HAWKEYE_BIND_IP", "")
    if not ip:
        try:
            ip = subprocess.run(["tailscale", "ip", "-4"], capture_output=True, text=True, timeout=5).stdout.split("\n")[0].strip()
        except (OSError, subprocess.SubprocessError):
            ip = ""
    if not ip:
        raise Stop("Tailscale IP 를 얻지 못했다 — --ip 나 HAWKEYE_BIND_IP 를 준다")
    return ip


def stream_is_up(ip: str, camera: str) -> bool:
    """그 경로에 지금 송출이 있는가 (읽어 본다)."""
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-rtsp_transport", "tcp", "-timeout", "3000000",
                            "-show_entries", "stream=codec_name", "-of", "csv=p=0", f"rtsp://{ip}:8554/{camera}"],
                           capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0 and bool(r.stdout.strip())


def detection_running() -> bool:
    try:
        return subprocess.run(["pgrep", "-f", "scripts/[l]ive_run.py"], capture_output=True, timeout=5).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def read_from(path: Path, offset: int) -> str:
    try:
        with open(path, "rb") as f:
            f.seek(offset)
            return f.read().decode("utf-8", "replace")
    except OSError:
        return ""


def wait_until(check, deadline: float, procs=(), every: float = 0.2) -> bool:
    """check() 가 참이 될 때까지. 제한 시각을 넘기면 False. procs 중 하나가 먼저 죽으면 Stop."""
    while time.time() < deadline:
        if check():
            return True
        for name, p in procs:
            if p.poll() is not None:
                raise Stop(f"{name} 가 먼저 끝났다 (종료 코드 {p.returncode})")
        time.sleep(every)
    return check()


def stop_group(proc: subprocess.Popen) -> None:
    """흘리기(bash → ffmpeg)를 세션째 끝낸다."""
    for sig, wait in ((signal.SIGTERM, 10), (signal.SIGKILL, 5)):
        try:
            os.killpg(proc.pid, sig)
        except (ProcessLookupError, PermissionError, AttributeError):
            proc.terminate()
        try:
            proc.wait(wait)
            return
        except subprocess.TimeoutExpired:
            continue


def end_detection(proc: subprocess.Popen, wait_s: float) -> bool:
    """탐지를 정상 종료시킨다 (SIGINT → 마지막 판정 · 경보 전송). 제때 끝났으면 True, 강제로 죽였으면 False."""
    if proc.poll() is not None:
        return True
    proc.send_signal(signal.SIGINT)
    try:
        proc.wait(wait_s)
        return True
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(10)
        return False


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="녹화본 두 편을 다시 흘리고 탐지를 같이 돌린다 (시연 다시 보기)")
    ap.add_argument("cam1", type=Path, help="매장 전체 카메라 녹화본")
    ap.add_argument("cam2", type=Path, help="진열대 카메라 녹화본 (cam1 과 같은 순간에 시작하게 잘라 둔 것)")
    ap.add_argument("--setup", required=True, help="그날 저장한 매장 세팅 이름 또는 latest (탐지의 --setup)")
    ap.add_argument("--sensor", type=Path, help="그날의 센서 기록 (jsonl)")
    ap.add_argument("--payment", type=Path, help="그날의 결제 기록 (jsonl)")
    ap.add_argument("--origin", help="영상 첫 장면의 그날 시각 (ISO8601, 시간대 포함) — 센서 · 결제 기록을 넣을 때 필요")
    ap.add_argument("--lead-sec", type=float, default=25.0, help="본 영상 앞에 첫 장면을 멈춰 보내는 시간 (기본 25초)")
    ap.add_argument("--tail-sec", type=float, default=8.0, help="본 영상 뒤에 마지막 장면을 더 보내는 시간 (기본 8초)")
    ap.add_argument("--video-only", action="store_true", help="센서 · 결제 없이 영상만으로 판정")
    ap.add_argument("--no-ai", action="store_true", help="AI 화면(cam1_ai · cam2_ai)을 보내지 않는다")
    ap.add_argument("--run-dir", type=Path, default=Path.home() / "hawkeye" / "demo" / "run", help="시연 전용 폴더 (돌릴 때마다 비운다)")
    ap.add_argument("--tracking", type=Path, default=Path(os.environ.get("HAWKEYE_TRACKING") or HERE.parents[1] / "tracking"),
                    help="experiments/tracking 폴더 (기본: 이 저장소의 것, 또는 HAWKEYE_TRACKING)")
    ap.add_argument("--python", default=os.environ.get("HAWKEYE_TRACKING_PYTHON") or sys.executable,
                    help="탐지를 돌릴 파이썬 (기본: HAWKEYE_TRACKING_PYTHON 또는 지금 파이썬)")
    ap.add_argument("--device", default="cuda:0")
    ap.add_argument("--ip", help="중계기 주소 (기본: Tailscale IP)")
    ap.add_argument("--alert-server", help="경보 서버 (기본 http://<ip>:8000, 'none' 이면 안 보냄)")
    ap.add_argument("--mediamtx-log", type=Path, default=Path(os.environ.get("HAWKEYE_MEDIAMTX_LOG") or Path.home() / "hawkeye" / "logs" / "mediamtx.log"))
    ap.add_argument("--out", default="demo_replay", help="탐지 기록 폴더 이름 (tracking/outputs 아래)")
    ap.add_argument("--dry-run", action="store_true", help="무엇을 할지만 보여 준다")
    args = ap.parse_args(argv)

    try:
        return run(args)
    except Stop as e:
        say(f"멈춤: {e}")
        return 2


def absolute(args) -> None:
    """경로를 부른 자리 기준 절대 경로로 — 탐지는 tracking 폴더에서 돌아 상대 경로가 다른 곳을 가리킨다."""
    for name in ("cam1", "cam2", "sensor", "payment", "run_dir", "tracking", "mediamtx_log"):
        value = getattr(args, name)
        if value is not None:
            setattr(args, name, Path(value).expanduser().resolve())


def run(args) -> int:
    absolute(args)
    for f in (args.cam1, args.cam2, args.sensor, args.payment):
        if f is not None and not Path(f).is_file():
            raise Stop(f"파일이 없다: {f}")
    feeding = not args.video_only and (args.sensor is not None or args.payment is not None)
    origin = None
    if feeding:
        origin = demo_feed.epoch(args.origin) if args.origin else None
        if origin is None:
            raise Stop("--sensor · --payment 를 넣으려면 --origin (영상 첫 장면의 그날 시각)이 필요하다")
    elif not args.video_only:
        say("센서 · 결제 기록을 주지 않았다 — 탐지는 기록을 기다리지만 아무것도 들어오지 않는다 (영상만 쓰려면 --video-only)")
    if args.lead_sec < 5:
        raise Stop("--lead-sec 는 5초 이상이어야 한다 (탐지가 붙을 시간)")

    ip = args.ip or tailscale_ip()
    alert = args.alert_server or f"http://{ip}:8000"
    alert = "" if alert == "none" else alert
    replay_cmd = replay_command(HERE.parent / "relay" / "replay-server.sh", args.cam1, args.cam2, args.lead_sec, args.tail_sec)
    live_cmd = live_command(args.python, args.tracking, ip, args.setup, args.run_dir, args.video_only,
                            args.device, alert, not args.no_ai, args.out)
    if args.dry_run:
        say("흘리기: " + " ".join(replay_cmd))
        say("탐지  : " + " ".join(live_cmd))
        if feeding:
            plan, skipped = demo_feed.plan_from_files(args.sensor, args.payment, origin, origin)
            say(f"넣을 기록 {len(plan)}건 (건너뜀 {skipped}): " + ", ".join(f"{k} +{at - origin:.1f}초" for at, k, _ in plan))
        return 0

    for cam in CAMERAS:
        if stream_is_up(ip, cam):
            raise Stop(f"{cam} 에 이미 송출이 있다 — 폰 송출이나 다른 다시 흘리기를 먼저 끈다")
    if detection_running():
        raise Stop("탐지(live_run.py)가 이미 돌고 있다 — 앱의 매장 세팅에서 먼저 멈춘다")
    if not (Path(args.tracking) / "scripts" / "live_run.py").is_file():
        raise Stop(f"탐지 코드를 찾지 못했다: {args.tracking}")

    prepare_run_dir(args.run_dir)
    replay_log, live_log = args.run_dir / "replay.log", args.run_dir / "live.log"
    log_start = args.mediamtx_log.stat().st_size if args.mediamtx_log.exists() else None
    stop_feed = threading.Event()
    feeder = None
    replay = live = None
    failed = False
    try:
        say(f"흘리기 시작 (첫 장면 {args.lead_sec:g}초 멈춤 → 본 영상 → 마지막 장면 {args.tail_sec:g}초)")
        # 자식은 따로 세션에 둔다 — 터미널의 Ctrl+C 가 자식에게 바로 가지 않고, 아래 정리에서 탐지에 SIGINT 를 한 번만 보낸다
        # (두 번 받으면 탐지가 마지막 판정 · 경보 전송을 하다 끊긴다).
        replay = subprocess.Popen(replay_cmd, stdout=open(replay_log, "ab"), stderr=subprocess.STDOUT, start_new_session=True)
        if log_start is not None:
            up = wait_until(lambda: published(read_from(args.mediamtx_log, log_start)), time.time() + 30, [("흘리기", replay)])
        else:       # 중계기 기록이 없으면 읽어 보는 것으로 (조금 늦게 잡힌다)
            up = wait_until(lambda: all(stream_is_up(ip, c) for c in CAMERAS), time.time() + 30, [("흘리기", replay)], every=0.5)
        if not up:
            raise Stop(f"30초 안에 송출이 열리지 않았다 — {replay_log} 를 본다")
        video_start = time.time() + args.lead_sec
        say(f"송출 열림. 본 영상은 {args.lead_sec:g}초 뒤에 시작한다")

        env = dict(os.environ, PYTHONUTF8="1", PYTHONUNBUFFERED="1")
        live = subprocess.Popen(live_cmd, cwd=str(args.tracking), stdout=open(live_log, "ab"), stderr=subprocess.STDOUT, env=env,
                                start_new_session=True)
        if not wait_until(lambda: ready(read_from(live_log, 0)), video_start - 2.0, [("탐지", live), ("흘리기", replay)]):
            raise Stop(f"탐지가 본 영상 시작 전에 준비되지 않았다 — --lead-sec 를 늘린다 (지금 {args.lead_sec:g}초, 기록 {live_log})")
        say(f"탐지 준비됨 (본 영상 시작 {video_start - time.time():.1f}초 전)")

        if feeding:
            plan, skipped = demo_feed.plan_from_files(args.sensor, args.payment, origin, video_start)
            say(f"센서 · 결제 기록 {len(plan)}건을 제때 넣는다 (건너뜀 {skipped})")
            feeder = threading.Thread(target=demo_feed.feed, args=(plan, args.run_dir),
                                      kwargs={"stop": stop_feed, "log": lambda s: print(s, flush=True)}, daemon=True)
            feeder.start()

        while replay.poll() is None:
            if live.poll() is not None:
                raise Stop(f"탐지가 도중에 끝났다 (종료 코드 {live.returncode}) — {live_log} 를 본다")
            time.sleep(0.5)
        if replay.returncode != 0:
            say(f"흘리기가 오류로 끝났다 (종료 코드 {replay.returncode}) — {replay_log}")
            failed = True
        else:
            say("흘리기 끝. 탐지를 마무리한다 (마지막 판정 · 경보 전송)")
    except (Stop, KeyboardInterrupt) as e:
        failed = True
        say(f"멈춤: {e}" if isinstance(e, Stop) else "멈춤 (Ctrl+C)")
    finally:
        stop_feed.set()
        if replay is not None and replay.poll() is None:
            stop_group(replay)
        if live is not None:
            if not end_detection(live, 90.0):
                say("탐지가 90초 안에 끝나지 않아 강제로 끝냈다 — 마지막 경보가 안 나갔을 수 있다")
                failed = True
            text = read_from(live_log, 0)
            for line in text.splitlines():
                if line.strip().startswith(("경보 전송", "받은 센서 기록", "받은 결제 기록", "AI 화면  ")):
                    say(line.strip())
            if has_unsent(text):
                say("못 보낸 경보가 있다 — 탐지 기록 폴더의 alerts_unsent.jsonl 에 내용이 남아 있다")
                failed = True
            if live.returncode not in (0, None) and not failed:
                say(f"탐지가 오류로 끝났다 (종료 코드 {live.returncode}) — {live_log}")
                failed = True
    say("실패" if failed else "끝")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
