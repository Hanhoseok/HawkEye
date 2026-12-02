"""실시간 카메라 자리 맞추기 — 실행을 시작할 때 첫 장면을 기준 화면(area_setting)에 맞춘다 (후속 88, limitations F-12).

구역 · 선반 띠 · 바닥 지도는 기준 화면 좌표로 그려져 있다. 채점은 영상마다 첫 장면을 기준 화면에 맞춰(호모그래피)
구역을 그 영상의 카메라 자리로 옮긴다 (sync_floor.py register → shoot3_eval.make_pair_zones). 실시간도 **같은 계산**을 쓴다:

    맞추기      sync_floor.register_frames   배경 SIFT + RANSAC, 영상 픽셀 → 기준 화면 픽셀
    실패 기준   sync_floor.MIN_INLIERS       일치점이 이보다 적으면 실패
    움직임 경고 sync_floor.DRIFT_WARN_PX     도는 중에 시작 때 자리에서 이보다 멀어지면 알린다 (채점의 '영상 안 이동' 기준)

기준 화면은 <폴더>/<카메라>.png (기본 outputs/live_ref/shoot<N>/). 없으면 그 회차의 area_setting.mp4 에서 만들어 거기 둔다
(지나가는 사람을 지운 중앙값 장면 — sync_floor.median_frame). **저장소에 없는 파일**이라 서버에는 따로 올린다.

한계: 호모그래피는 카메라가 제자리에서 돌아간 것을 되돌린다. 카메라를 다른 자리로 옮긴 것(시점이 바뀜)은 못 되돌린다 —
일치점 수는 넘어도 구역이 어긋날 수 있다. 얼마나 옮겨졌는지(px)는 알려 주지만 '여기까지는 괜찮다'는 선은 없다.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SIZE = (1920, 1080)
"""기준 화면의 크기 — 구역 옮기기(shoot3_eval.SIZE)와 같다. 다른 크기의 장면은 이 크기로 바꿔서 맞춘다."""


def read_image(path: Path) -> np.ndarray | None:
    """한글 경로에서도 읽는다 (cv2.imread 는 Windows 한글 경로를 못 연다)."""
    try:
        return cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)
    except (OSError, ValueError):
        return None


def write_image(path: Path, image: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    ok, buf = cv2.imencode(path.suffix, image)
    if not ok:
        raise ValueError(f"{path} 로 저장하지 못함")
    buf.tofile(str(path))


def reference_frame(folder: Path, camera: str, video: Path | None = None) -> np.ndarray:
    """기준 화면. <folder>/<camera>.png 가 있으면 그것, 없으면 video(area_setting.mp4)의 중앙값 장면을 만들어 저장한다."""
    path = Path(folder) / f"{camera}.png"
    if path.exists():
        image = read_image(path)
        if image is None:
            raise SystemExit(f"기준 화면을 읽지 못함: {path}")
        return image
    if video is None or not Path(video).exists():
        raise SystemExit(f"기준 화면이 없다: {path}\n"
                         f"  이 파일을 올리거나 (촬영한 컴퓨터에서 한 번 실행하면 생긴다), {video} 를 그 자리에 둔다.\n"
                         "  자리 맞추기 없이 돌리려면 --no-align (구역을 그린 자리 그대로).")
    import sync_floor

    image = sync_floor.median_frame(Path(video))
    write_image(path, image)   # PNG — 손실이 없어 영상에서 바로 만든 것과 같다
    print(f"기준 화면을 만들었다: {path}")
    return image


def first_frame(source, tries: int = 60) -> np.ndarray | None:
    """그 입력(rtsp 주소 · 장치 번호 · 영상 파일)의 첫 장면. 못 읽으면 None."""
    from src.inputs.live_source import normalize_source

    cap = cv2.VideoCapture(normalize_source(source))
    try:
        for _ in range(tries):
            ok, frame = cap.read()
            if ok and frame is not None:
                return frame
            time.sleep(0.05)
    finally:
        cap.release()
    return None


def to_size(frame: np.ndarray) -> np.ndarray:
    return frame if (frame.shape[1], frame.shape[0]) == SIZE else cv2.resize(frame, SIZE, interpolation=cv2.INTER_AREA)


def moved_px(h: np.ndarray, points, base: np.ndarray | None = None) -> float:
    """기준 화면의 점들이 이 자리(h)의 화면에서 base 자리(없으면 기준 화면)보다 얼마나 옮겨졌나 — 가장 큰 거리(px).
    채점의 '영상 안 이동'(sync_floor.register 의 drift)과 같은 셈."""
    pts = np.float32(points).reshape(-1, 1, 2)
    a = cv2.perspectiveTransform(pts, np.linalg.inv(base if base is not None else np.eye(3))).reshape(-1, 2)
    b = cv2.perspectiveTransform(pts, np.linalg.inv(h)).reshape(-1, 2)
    return float(np.max(np.hypot(*(a - b).T)))


@dataclass
class Alignment:
    h: np.ndarray
    """영상 픽셀 → 기준 화면 픽셀 (1920×1080 기준)."""
    inliers: int
    matches: int
    moved: float
    """기준 화면에서 옮겨진 거리 (px, 바닥 표시 4점 중 가장 큰 값)."""


def align(ref: np.ndarray, frame: np.ndarray, points) -> tuple[Alignment | None, int, int]:
    """장면을 기준 화면에 맞춘다 → (맞춘 결과 또는 None, 일치점, 후보 수). 일치점이 MIN_INLIERS 미만이면 None."""
    import sync_floor

    h, inliers, matches = sync_floor.register_frames(ref, to_size(frame))
    if h is None or inliers < sync_floor.MIN_INLIERS:
        return None, inliers, matches
    return Alignment(h, inliers, matches, moved_px(h, points)), inliers, matches


class MoveWatch:
    """도는 중에 카메라가 움직였는지 본다 — every_s 초마다 한 장면을 기준 화면에 다시 맞춰 시작 때 자리와 견준다.
    맞추기는 뒤 스레드에서 한다 (판정을 멈추지 않는다). 구역은 다시 옮기지 않는다 — 알리기만 한다."""

    def __init__(self, camera: str, ref: np.ndarray, start: Alignment, points, every_s: float = 60.0,
                 report=print, clock=time.time) -> None:
        self.camera, self.ref, self.start, self.points = camera, ref, start, points
        self.every_s, self.report, self.clock = every_s, report, clock
        self.next_at = clock() + every_s
        self.busy = False
        self.checks = 0
        self.warnings = 0

    def check(self, image: np.ndarray) -> None:
        import sync_floor

        self.checks += 1
        now, inliers, matches = align(self.ref, image, self.points)
        if now is None:
            self.warnings += 1
            self.report(f"  [자리] {self.camera}: 기준 화면에 못 맞춤 (일치 {inliers}/{matches}) — 가려졌거나 카메라가 크게 움직였다")
            return
        moved = moved_px(now.h, self.points, self.start.h)
        if moved > sync_floor.DRIFT_WARN_PX:
            self.warnings += 1
            self.report(f"  [자리] {self.camera}: 시작 때보다 {moved:.1f}px 움직였다 — 구역이 어긋난다. 다시 시작하면 새 자리로 맞춘다")

    def note(self, image: np.ndarray | None) -> None:
        """장면마다 부른다. 때가 됐고 앞 확인이 끝났으면 이 장면으로 확인을 시작한다."""
        if image is None or self.every_s <= 0 or self.busy or self.clock() < self.next_at:
            return
        self.busy, self.next_at = True, self.clock() + self.every_s
        copy = image.copy()

        def run():
            try:
                self.check(copy)
            finally:
                self.busy = False
        threading.Thread(target=run, daemon=True).start()
