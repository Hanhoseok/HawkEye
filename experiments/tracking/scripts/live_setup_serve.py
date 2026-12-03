"""매장에서 하는 세팅 화면의 서버 — 두 카메라의 스트림을 받아, 사람이 화면에서 바닥 점과 구역을 잡게 한다 (후속 91, F-12).

    python scripts/live_setup_serve.py --shoot 4 \
        --camera angle1=<매장 카메라> --camera angle0=<진열대 카메라> \
        [--host <이 컴퓨터의 Tailscale IP>] [--port 8780] [--run-args "--device cuda:0 --alert-server http://… --sensor-dir … --payment-dir …"]
    → 폰 · 노트북 브라우저로 http://<이 컴퓨터>:8780/ 을 연다

화면이 이끄는 순서 (scripts/live_setup.html)
  1. 빈 바닥 찍기        바닥에 아무것도 없고 사람이 화면 밖일 때 두 카메라의 장면을 받는다 (놓은 것을 찾을 때 견줄 장면).
  2. 바닥 점             "바닥에 물건 4개를 네모로 놓으세요" → 놓은 장면을 받는다 → 두 화면에서 그 4개를 짚는다 → 가로 · 세로 cm 를 적는다.
  3. 구역                그날의 화면 위에서 바닥 구역(매장 카메라)과 선반 · 레인(진열대 카메라)을 끌어 맞춘다. 처음 그림은 --shoot 회차의 구역.
  4. 저장 → 세팅 끝 → 탐지 시작   outputs/live_setup/<이름>/ 에 남기고 scripts/live_run.py --setup <이름> 을 띄운다.

규칙: cm 는 그날 놓은 4개가 정하고, 구역은 그날의 화면 위에 둔다 (scripts/live_setup.py 의 '매장에서 놓은 것으로 기준 잡기').
기본은 이 컴퓨터(127.0.0.1)에서만 열린다. 폰에서 열려면 --host 에 이 컴퓨터의 Tailscale IP 를 준다 — 로그인이 없으니 닫힌 망의 주소에만 연다
(팀 서버의 RTSP · 경보 서버도 Tailscale IP 에만 연다, experiments/app-pos/relay/README.md). 0.0.0.0 은 모든 망에 열리니 쓰지 않는다.
화면이 시킬 수 있는 일은 '장면 받기 · 기준 저장 · live_run 띄우기/멈추기'뿐이고, live_run 의 인자는 이 명령줄(--run-args)에서만 정한다.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import live_align  # noqa: E402
import live_setup  # noqa: E402

PAGE = Path(__file__).with_name("live_setup.html")
CAMERAS = live_setup.CAMERAS
LABELS = {"angle1": "매장 카메라", "angle0": "진열대 카메라"}
LOG_LINES = 40


class Wizard:
    """세팅 한 번의 상태 — 받은 장면 · 달라진 덩어리 · 처음 그림 · 저장한 기준 · 띄운 실행."""

    def __init__(self, shoot: int, sources: dict, home: Path | None = None, run_args: list[str] | None = None,
                 seconds: float = 2.0, reference: Path | None = None, grabber=None, launcher=None) -> None:
        import shoots

        self.shoot, self.sources, self.seconds = shoot, dict(sources), seconds
        self.profile = shoots.get(shoot)
        self.home = Path(home or live_setup.HOME)
        self.run_args = list(run_args or [])
        self.reference = Path(reference).expanduser() if reference else ROOT / "outputs" / "live_ref" / f"shoot{shoot}"
        self.grabber = grabber or live_setup.grab
        self.launcher = launcher or self._launch
        self.frames: dict[str, dict] = {"empty": {}, "placed": {}}
        self.stamp: dict[str, str] = {}
        self.things: dict[str, list] = {cam: [] for cam in CAMERAS}
        self.proposal: dict | None = None
        self.notes: list[str] = []
        self.saved: str | None = None
        self.proc = None
        self.started: str | None = None
        self.lock = threading.Lock()

    # ------------------------------------------------------------------ 장면
    def grab(self, what: str) -> dict:
        if what not in self.frames:
            raise ValueError(f"모르는 장면: {what}")
        with ThreadPoolExecutor(max_workers=len(CAMERAS)) as pool:
            got = dict(zip(CAMERAS, pool.map(lambda cam: self.grabber(self.sources[cam], self.seconds), CAMERAS)))
        missing = [LABELS[cam] for cam, frame in got.items() if frame is None]
        if missing:
            raise ValueError(f"장면을 못 받음: {', '.join(missing)} — 폰이 송출 중인지 본다")
        with self.lock:
            self.frames[what] = {cam: live_align.to_size(frame) for cam, frame in got.items()}
            self.stamp[what] = time.strftime("%H:%M:%S")
            if what == "placed":
                self.saved = None
                self._after_placed()
        return self.state()

    def _after_placed(self) -> None:
        """놓은 장면을 받은 뒤: 빈 바닥과 견줘 달라진 덩어리, 그 회차 구역으로 만든 처음 그림."""
        self.notes = []
        hs = {}
        for cam in CAMERAS:
            frame = self.frames["placed"][cam]
            empty = self.frames["empty"].get(cam)
            self.things[cam] = live_setup.things_changed(empty, frame) if empty is not None else []
            try:
                ref = live_align.reference_frame(self.reference, cam, getattr(self.profile, cam) / "area_setting.mp4")
                got, inliers, matches = live_align.align(ref, frame, live_setup.base_marks(self.profile.zones, cam))
            except (SystemExit, Exception) as e:   # 기준 화면이 없는 컴퓨터 (5차) — 같은 화면 비율 자리에 그린다
                got, inliers, matches = None, 0, 0
                self.notes.append(f"{LABELS[cam]}: {self.shoot}차 기준 화면을 못 읽음 ({type(e).__name__})")
            hs[cam] = got.h if got is not None else None
            self.notes.append(f"{LABELS[cam]}: 처음 그림을 " + (
                f"{self.shoot}차 기준 화면에 맞춰 옮김 ({got.moved:.0f}px, 일치 {inliers}/{matches})" if got is not None
                else f"{self.shoot}차 때의 화면 자리 그대로 둠 (기준 화면에 못 맞춤) — 끌어서 맞춘다"))
        self.proposal = live_setup.propose(self.profile.zones, hs)

    def jpeg(self, what: str, cam: str) -> bytes | None:
        frame = self.frames.get(what, {}).get(cam)
        if frame is None:
            return None
        return cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes()

    def check_jpeg(self, cam: str) -> bytes | None:
        path = self.home / str(self.saved) / f"check_{cam}.jpg" if self.saved else None
        return path.read_bytes() if path and path.exists() else None

    # ------------------------------------------------------------------ 바닥 점 · 저장
    def marks(self, cam: str, points: list) -> dict:
        """짚은 네 점 → 달라진 덩어리 가운데로 붙이고 번호를 붙인 네 점 (그날 화면 픽셀)."""
        if cam not in CAMERAS or len(points) != 4:
            raise ValueError("바닥 점은 카메라마다 4개")
        snapped = [live_setup.snap(p, self.things.get(cam) or []) for p in points]
        moved = sum(1 for a, b in zip(points, snapped) if np.hypot(a[0] - b[0], a[1] - b[1]) > 0.5)
        return {"points": [list(p) for p in live_setup.order_marks(cam, snapped)], "snapped": moved}

    def save(self, payload: dict) -> dict:
        if not self.frames["placed"]:
            raise ValueError("먼저 물건을 놓은 장면을 받는다")
        marks = {cam: [tuple(map(float, p)) for p in (payload.get("marks") or {}).get(cam) or []] for cam in CAMERAS}
        rect = payload.get("rect") or {}
        try:
            cm = live_setup.rect_floor(float(rect.get("width") or 0), float(rect.get("depth") or 0))
        except ValueError as e:
            return {"ok": False, "errors": [str(e)], "warnings": []}
        zones, detail = payload.get("floor_zones") or [], payload.get("detail") or {}
        errors, warns = live_setup.check_day(marks, cm, zones, detail)
        if errors:
            return {"ok": False, "errors": errors, "warnings": warns}
        with self.lock:
            name = time.strftime("%Y%m%d-%H%M%S")
            folder = self.home / name
            made = live_setup.day_zones(folder / "zones", marks, cm, zones, detail)
            live_setup.save_day(folder, self.shoot, self.frames["placed"], marks, cm, made, self.sources,
                                {"moved": (self.proposal or {}).get("moved", {})}, self.home)
            (folder / "wizard.json").write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
            self.saved = name
        return {"ok": True, "errors": [], "warnings": warns, "name": name}

    # ------------------------------------------------------------------ 실행
    def command(self) -> list[str]:
        cmd = [sys.executable, str(ROOT / "scripts" / "live_run.py"), "--setup", str(self.saved)]
        for cam in CAMERAS:
            cmd += ["--camera", f"{cam}={self.sources[cam]}"]
        return cmd + self.run_args

    def _launch(self, cmd: list[str], log: Path):
        env = dict(os.environ, PYTHONUTF8="1", PYTHONUNBUFFERED="1")
        return subprocess.Popen(cmd, cwd=str(ROOT), stdout=open(log, "ab"), stderr=subprocess.STDOUT, env=env)

    def start(self) -> dict:
        with self.lock:
            if not self.saved:
                raise ValueError("먼저 세팅을 저장한다")
            if self.proc is not None and self.proc.poll() is None:
                raise ValueError("이미 탐지가 돌고 있다")
            self.proc = self.launcher(self.command(), self.log_path())
            self.started = time.strftime("%H:%M:%S")
        return self.run_state()

    def stop(self) -> dict:
        with self.lock:
            if self.proc is not None and self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=10)
                except Exception:
                    self.proc.kill()
        return self.run_state()

    def log_path(self) -> Path:
        return self.home / str(self.saved) / "run.log"

    def run_state(self) -> dict:
        running = self.proc is not None and self.proc.poll() is None
        lines: list[str] = []
        if self.saved and self.log_path().exists():
            lines = self.log_path().read_text(encoding="utf-8", errors="replace").splitlines()[-LOG_LINES:]
        return {"running": running, "code": None if self.proc is None or running else self.proc.poll(),
                "started": self.started, "log": lines}

    def state(self) -> dict:
        return {"shoot": self.shoot, "size": list(live_setup.SIZE), "labels": LABELS, "stamp": dict(self.stamp),
                "things": {cam: self.things[cam] for cam in CAMERAS}, "proposal": self.proposal, "notes": list(self.notes),
                "saved": self.saved, "run": self.run_state()}


def handle(wizard: Wizard, method: str, path: str, body: dict | None) -> tuple[int, str, bytes]:
    """요청 하나 → (상태 코드, 종류, 내용). 시험에서 서버 없이 부른다."""
    js = lambda data, code=200: (code, "application/json; charset=utf-8", json.dumps(data, ensure_ascii=False).encode("utf-8"))
    path = path.split("?")[0]
    try:
        if method == "GET" and path in ("/", "/index.html"):
            return 200, "text/html; charset=utf-8", PAGE.read_bytes()
        if method == "GET" and path == "/api/state":
            return js(wizard.state())
        if method == "GET" and path == "/api/run":
            return js(wizard.run_state())
        parts = path.strip("/").split("/")
        if method == "GET" and len(parts) == 3 and parts[0] == "frame" and parts[2].endswith(".jpg"):
            data = wizard.jpeg(parts[1], parts[2][:-4])
            return (200, "image/jpeg", data) if data else js({"error": "장면이 없다"}, 404)
        if method == "GET" and len(parts) == 2 and parts[0] == "check" and parts[1].endswith(".jpg"):
            data = wizard.check_jpeg(parts[1][:-4])
            return (200, "image/jpeg", data) if data else js({"error": "확인 그림이 없다"}, 404)
        if method == "POST" and path == "/api/grab":
            return js(wizard.grab(str((body or {}).get("what"))))
        if method == "POST" and path == "/api/marks":
            return js(wizard.marks(str((body or {}).get("camera")), (body or {}).get("points") or []))
        if method == "POST" and path == "/api/save":
            return js(wizard.save(body or {}))
        if method == "POST" and path == "/api/start":
            return js(wizard.start())
        if method == "POST" and path == "/api/stop":
            return js(wizard.stop())
    except ValueError as e:
        return js({"error": str(e)}, 400)
    return js({"error": "없는 주소"}, 404)


def make_handler(wizard: Wizard):
    class Handler(BaseHTTPRequestHandler):
        # 응답마다 연결을 끊지 않는다 (HTTP/1.1, 길이는 Content-Length 로 알린다). 응답 직후 끊으면 받는 쪽 길에 따라
        # 끝이 잘려 도착한다 — 안드로이드 웹뷰가 ERR_CONTENT_LENGTH_MISMATCH 로 화면을 안 연다 (후속 92).
        protocol_version = "HTTP/1.1"
        timeout = 30          # 말이 없는 연결은 30초 뒤 놓는다

        def _reply(self, method: str) -> None:
            body = None
            if method == "POST":
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                try:
                    body = json.loads(raw.decode("utf-8")) if raw else {}
                except ValueError:
                    body = {}
            code, kind, data = handle(wizard, method, self.path, body)
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:   # noqa: N802
            self._reply("GET")

        def do_POST(self) -> None:   # noqa: N802
            self._reply("POST")

        def log_message(self, *args) -> None:
            pass

    return Handler


def main() -> int:
    import shoots

    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--camera", action="append", default=[], metavar="이름=입력", required=True,
                    help="angle1=<매장 카메라> · angle0=<진열대 카메라> (rtsp 주소, USB 번호, 영상 파일). 둘 다 준다")
    ap.add_argument("--shoot", type=int, choices=sorted(shoots.SHOOTS), default=4,
                    help="처음 그림(구역)과 판정 기준을 가져올 촬영 회차 (기본 4)")
    ap.add_argument("--host", default="127.0.0.1", help="열 주소 (기본 이 컴퓨터만. 폰에서 열려면 이 컴퓨터의 Tailscale IP — 0.0.0.0 은 모든 망에 열리니 쓰지 않는다)")
    ap.add_argument("--port", type=int, default=8780)
    ap.add_argument("--seconds", type=float, default=2.0, help="가운데값 장면을 만들 시간 (기본 2초)")
    ap.add_argument("--reference", metavar="폴더", help="그 회차의 기준 화면 폴더 (<카메라>.png). 없으면 처음 그림을 맞추지 않고 그대로 둔다")
    ap.add_argument("--run-args", default="", help='탐지를 띄울 때 live_run.py 에 더할 인자 (예: "--device cuda:0 --alert-server http://…")')
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    given = dict(spec.partition("=")[::2] for spec in args.camera)
    for cam in CAMERAS:
        if not given.get(cam):
            ap.error(f"--camera {cam}=<입력> 이 없다 (angle1 = 매장 카메라, angle0 = 진열대 카메라)")
    wizard = Wizard(args.shoot, given, run_args=shlex.split(args.run_args), seconds=args.seconds, reference=args.reference)
    server = ThreadingHTTPServer((args.host, args.port), make_handler(wizard))
    print(f"세팅 화면: http://{'127.0.0.1' if args.host in ('0.0.0.0', '') else args.host}:{args.port}/  ({args.shoot}차 바탕)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        wizard.stop()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
