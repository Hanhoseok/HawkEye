"""AI 화면 — 탐지가 본 것(사람 상자 · 번호 · 경보 단계 · 상품 상자)을 장면에 그려 관리자 앱 라이브로 보낸다.

    관리자 앱 라이브의 'AI 탐지 화면' 스위치 → rtsp://<서버>:8554/cam1_ai · cam2_ai

보내기는 app-pos 의 `hawkeye_client.FrameStreamer` 가 한다 (카메라마다 최신 장면 1장만 들고 고정 속도로 ffmpeg 에 쓴다 —
밀려도 탐지를 멈추지 않는다). 여기서는 그림만 그린다. 판정에는 아무것도 돌려주지 않는다 — 보기만 하는 출구다.

    view = AiView(FrameStreamer(), {"angle1": "cam1", "angle0": "cam2"}, overview="angle1")
    pipe.frame_hooks.append(view)        # MultiCameraPipeline 이 장면마다 부른다
    ...
    view.close()

글자는 영문 · 숫자만 쓴다 (OpenCV 글꼴에 한글이 없다): P3 = 손님 3, ALERT = 위험 경보, WARN = 주의, REVIEW = 확인 필요.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Any, Callable, Iterable

import cv2

from ..core.types import RiskLevel

log = logging.getLogger(__name__)

_FONT = cv2.FONT_HERSHEY_SIMPLEX
_PLAIN = (90, 200, 60)        # 초록 (BGR) — 경보가 없는 손님
_UNKNOWN = (150, 150, 150)    # 아직 번호가 없는 사람
_PRODUCT = (230, 200, 60)     # 상품 상자
_LEVELS = {
    RiskLevel.HIGH_RISK: ((40, 40, 235), "ALERT"),
    RiskLevel.REVIEW: ((0, 150, 255), "REVIEW"),
    RiskLevel.WARNING: ((0, 190, 255), "WARN"),
}


def _tag(canvas: Any, text: str, x: int, y: int, color: tuple, scale: float = 0.5) -> None:
    """색 바탕 위 검은 글자. 화면 밖으로 나가지 않게 안으로 민다."""
    (tw, th), base = cv2.getTextSize(text, _FONT, scale, 1)
    x = max(0, min(x, canvas.shape[1] - tw - 6))
    y = max(th + base + 4, y)
    cv2.rectangle(canvas, (x, y - th - base - 4), (x + tw + 6, y), color, -1)
    cv2.putText(canvas, text, (x + 3, y - base - 2), _FONT, scale, (0, 0, 0), 1, cv2.LINE_AA)


def draw(image: Any, people: Iterable, products: Iterable | None = None, levels: dict | None = None,
         resolve: Callable[[int], int] | None = None, width: int = 960) -> Any:
    """장면을 width 폭으로 줄이고 그 위에 그린 새 그림을 돌려준다 (원본은 그대로).

    people: 상자(bbox)와 person_id 를 가진 관찰 (IdentityObservation · TrackObservation). 번호가 없거나 0 이하면 회색 상자만.
    products: [[종류, x1, y1, x2, y2, 점수], …] — 판정에 넘기는 상품 상자와 같은 모양.
    levels: {손님 번호: RiskLevel} — 경보가 난 손님은 그 단계의 색과 말로.
    resolve: 합쳐지기 전 번호 → 지금 번호."""
    h, w = image.shape[:2]
    k = min(1.0, width / float(w)) if w else 1.0
    size = (max(2, int(round(w * k)) // 2 * 2), max(2, int(round(h * k)) // 2 * 2))   # 인코더는 짝수 크기만 받는다
    canvas = cv2.resize(image, size, interpolation=cv2.INTER_AREA) if size != (w, h) else image.copy()
    kx, ky = size[0] / float(w), size[1] / float(h)
    for item in products or []:
        name, x1, y1, x2, y2 = item[0], *(float(v) for v in item[1:5])
        p1, p2 = (int(x1 * kx), int(y1 * ky)), (int(x2 * kx), int(y2 * ky))
        cv2.rectangle(canvas, p1, p2, _PRODUCT, 1)
        cv2.putText(canvas, str(name), (p1[0], max(10, p1[1] - 3)), _FONT, 0.35, _PRODUCT, 1, cv2.LINE_AA)
    for obs in people or []:
        x1, y1, x2, y2 = (float(v) for v in obs.bbox)
        p1, p2 = (int(x1 * kx), int(y1 * ky)), (int(x2 * kx), int(y2 * ky))
        pid = getattr(obs, "person_id", None)
        if pid is None or pid <= 0:
            cv2.rectangle(canvas, p1, p2, _UNKNOWN, 1)
            continue
        if resolve is not None:
            pid = resolve(pid)
        color, word = _LEVELS.get((levels or {}).get(pid), (_PLAIN, ""))
        cv2.rectangle(canvas, p1, p2, color, 3 if word else 2)
        _tag(canvas, f"P{pid} {word}".strip(), p1[0], p1[1], color)
    return canvas


def load_streamer(client_path: str | Path, rtsp_base: str | None = None, **options) -> Any:
    """app-pos 의 FrameStreamer 를 만든다 (경보 전송 모듈과 같은 폴더 — alerts.client_path)."""
    path = str(Path(client_path).resolve())
    if path not in sys.path:
        sys.path.insert(0, path)
    from hawkeye_client import FrameStreamer

    return FrameStreamer(rtsp_base or None, **options)


class AiView:
    """MultiCameraPipeline.frame_hooks 에 넣는다. 어떤 오류도 탐지 쪽으로 올리지 않는다."""

    def __init__(self, streamer: Any, cameras: dict[str, str], overview: str, width: int = 960) -> None:
        self.streamer = streamer
        self.cameras = dict(cameras)
        """{탐지의 카메라 이름: 보낼 카메라 이름} (예: angle1 → cam1 — cam1_ai 로 나간다)."""
        self.overview = overview
        """판정이 나오는 카메라. 경보 단계 색은 이 카메라에만 칠한다 — 다른 카메라는 손님 번호가 따로다."""
        self.width = width
        self.levels: dict[int, RiskLevel] = {}
        self.failed = 0

    def __call__(self, camera: str, frame: Any, step: Any, products: Any, events: Iterable,
                 resolve: Callable[[int], int] | None) -> None:
        try:
            for e in events or []:
                self.levels[e.person_id] = e.level        # 마지막 판정 — CLEAR 가 오면 색이 풀린다
            target = self.cameras.get(camera)
            image = getattr(frame, "image", None)
            if target is None or image is None:
                return
            levels = self.levels if camera == self.overview else None
            self.streamer.push(target, draw(image, step.drawable, products, levels, resolve, self.width))
        except Exception:
            self.failed += 1
            if self.failed == 1:
                log.exception("AI 화면을 못 보냄 (%s) — 탐지는 계속한다", camera)

    def close(self) -> str:
        try:
            stats = self.streamer.stats()
            self.streamer.close()
        except Exception:
            log.exception("AI 화면 송출을 닫지 못함")
            return "AI 화면         : 닫는 중 오류"
        sent = ", ".join(f"{cam} {s.get('sent', 0)}장" for cam, s in sorted(stats.items())) or "보낸 것 없음"
        return f"AI 화면         : {sent}" + (f" (그리기 · 넘기기 실패 {self.failed}번)" if self.failed else "")
