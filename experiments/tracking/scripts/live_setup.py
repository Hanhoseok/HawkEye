"""실시간 실행 전에 그날의 기준을 잡는다 — 두 카메라의 스트림에서 기준 화면과 바닥 표시를 받아 그날의 구역을 만든다 (후속 90, F-12).

    ① 기준 잡기   python scripts/live_setup.py --camera angle1=<매장 카메라> --camera angle0=<진열대 카메라> --shoot 4
    ② 실행        python scripts/live_run.py --setup latest --camera angle1=… --camera angle0=… (그 밖은 전과 같다)

녹화본은 촬영 날마다 area_setting(빈 매장 + 바닥 표시) 영상으로 기준을 잡고, 영상마다 첫 장면을 그 기준에 맞췄다.
실시간도 같은 두 단계다: ① 이 그날의 area_setting, ② 가 영상마다 맞추기 (scripts/live_align.py, 후속 88).

① 이 하는 일 (카메라마다)
  1. 스트림에서 몇 초를 받아 가운데값 장면을 만든다 (지나가는 사람 · 깨진 첫 장면을 지운다) — 그날의 기준 화면.
  2. 그 장면을 --shoot 회차의 기준 화면에 맞춘다 (배경 특징점, 채점과 같은 계산) → '맞추기'.
  3. 바닥 표시 4점을 찾는다. 노란 메모지는 스스로 찾고 (sync_floor.note_centers), 흰 테이프는 못 찾아 --mark-points 로 받는다.
  4. 바닥 지도를 어느 쪽으로 잡을지 정한다 (아래 '바닥을 무엇으로').
  5. 그날 자리의 구역 폴더 · 확인 그림을 남긴다.

    outputs/live_setup/<이름>/angle0.png · angle1.png   그날의 기준 화면
                             /zones/                    floor.yaml · angle0.yaml · floor_angle0.yaml · band_map.yaml (그날 자리)
                             /check_angle0.jpg · check_angle1.jpg   구역 · 바닥 격자를 겹친 그림 — 눈으로 보고 시작한다
                             /setup.json                무엇으로 잡았는지

바닥을 무엇으로 (--floor-from, 기본 auto)
  바닥 표시가 뜻을 가지려면 **그 회차 때와 같은 바닥 자리에 붙어 있어야** 한다 (그 자리의 cm 를 알기 때문).
  다른 자리에 붙인 표시는 cm 를 몰라 기준이 못 된다.
    맞추기 됨 + 표시 4점을 찾음 + 둘이 MARK_AGREE_PX 안에서 같음   → 맞추기로. 표시는 검산 (둘이 같으니 자리가 맞다)
        둘이 같을 때 맞추기 값을 쓰는 까닭: 더 정밀하다 (3차 기준 장면을 돌려 본 것 — 맞추기 0.3px, 화면 끝에 잘린 표시 2.9px).
    맞추기 됨 + 표시를 못 찾음 (없음 · 가려짐 · 흰 테이프)            → 맞추기로, 검산 없음 (후속 88 과 같다)
    맞추기 됨 + 표시를 찾았는데 맞춘 자리와 다름                      → 멈춘다. 둘 중 무엇이 참인지는 사람만 안다:
        --floor-from marks   표시는 그 회차 자리 그대로다 — 카메라를 다른 자리로 옮겼다
        --floor-from align   표시를 다른 자리에 붙였다 (또는 표시가 아닌 것을 찾았다) — 카메라는 제자리에서 돌아가기만 했다
    맞추기 안 됨                                                     → 멈춘다. 카메라가 다른 곳을 본다.
        표시가 그 회차 자리 그대로면 --floor-from marks 로 바닥은 잡힌다. 진열대 카메라의 선반 · 레인 구역은 화면에 그린 것이라
        (선반은 바닥 면이 아니다) 표시로 못 옮긴다 — 그날의 기준 화면 위에 다시 그려 --lanes <angle0.yaml> 로 준다.

한계: 맞추기는 카메라가 제자리에서 돌아간 것만 되돌린다 (live_align 과 같다). **다른 자리로 옮긴 카메라도 맞추기를 통과할 수 있다**
(3차 기준 + 4차 영상: 일치 153/479 · 1043/1417 — 맞는 자리와 겹쳐 일치 수 · 비율로 못 가른다). 막는 것은 바닥 표시 검산과 확인 그림이다. count_source · top_merge 같은 '자리에 맞춘 값'은
그 회차의 값을 그대로 쓴다 — 첫 장면으로는 못 정한다 (정상 영상 여러 편으로 고르는 값).
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import live_align  # noqa: E402

SIZE = live_align.SIZE
HOME = ROOT / "outputs" / "live_setup"
CAMERAS = ("angle1", "angle0")
MARK_AGREE_PX = 5.0
"""찾은 바닥 표시와 맞추기로 본 표시 자리가 이 안이면 같다고 본다 — 움직임 알림(sync_floor.DRIFT_WARN_PX)과 같은 값.
3차 area_setting 을 66px 까지 돌려 본 장면 20개에서 온전히 보이는 표시는 가장 커도 0.44px 달랐다 (docs/multiview-progress.md 후속 90).
화면 아래 끝에 잘린 표시는 가운데를 어림해 8 ~ 11px 까지 어긋난다 — 검산에서 뺀다."""
FLOOR_FILE = {"angle1": "floor.yaml", "angle0": "floor_angle0.yaml"}


# ---------------------------------------------------------------------- 장면 받기

def grab(source, seconds: float = 2.0, count: int = 9, tries: int = 60, opener=None, clock=time.time) -> np.ndarray | None:
    """그 입력(rtsp 주소 · 장치 번호 · 영상 파일)에서 seconds 초 동안 count 장을 고르게 받아 가운데값 장면을 만든다.
    seconds 가 0 이면 첫 장면 그대로. 못 읽으면 None. 실시간 입력은 벽시계로, 파일은 장면 수로 센다."""
    from src.inputs.live_source import is_live_source, normalize_source

    cap = (opener or cv2.VideoCapture)(normalize_source(source))
    try:
        first = None
        for _ in range(tries):
            ok, frame = cap.read()
            if ok and frame is not None:
                first = frame
                break
            time.sleep(0.05)
        if first is None or seconds <= 0 or count <= 1:
            return first
        frames = [first]
        if is_live_source(source):
            start, gap = clock(), seconds / (count - 1)
            while clock() - start < seconds + gap and len(frames) < count:
                ok, frame = cap.read()
                if not ok or frame is None:
                    time.sleep(0.02)
                    continue
                if clock() - start >= gap * len(frames):
                    frames.append(frame)
        else:
            fps = float(cap.get(cv2.CAP_PROP_FPS) or 0) or 30.0
            step = max(1, int(round(fps * seconds / (count - 1))))
            i = 0
            while len(frames) < count:
                ok, frame = cap.read()
                if not ok or frame is None:
                    break
                i += 1
                if i % step == 0:
                    frames.append(frame)
        same = [f for f in frames if f.shape == first.shape]
        return np.median(np.stack(same), axis=0).astype(np.uint8)
    finally:
        cap.release()


# ---------------------------------------------------------------------- 바닥 표시

def base_marks(zones: Path, camera: str) -> list[tuple[float, float]]:
    """그 구역 폴더의 바닥 표시 4점 (기준 화면 픽셀, 1920×1080)."""
    raw = yaml.safe_load((Path(zones) / FLOOR_FILE[camera]).read_text(encoding="utf-8"))
    return [(float(x) * SIZE[0], float(y) * SIZE[1]) for x, y in raw["calibration"]["image"]]


def find_marks(frame: np.ndarray, near, marker: str) -> tuple[list[tuple[float, float]] | None, list[str], set[int]]:
    """바닥 표시 4점을 near 둘레에서 찾는다 → (4점 또는 None, 알림, 화면 아래 끝에 잘린 표시의 번호 0~3).
    하나라도 못 찾으면 None. 잘린 표시는 가운데를 어림한 것이라 덜 정확하다."""
    if marker != "yellow":
        return None, ["흰 테이프는 바닥 타일과 색이 비슷해 스스로 못 찾는다 (--mark-points 로 줄 수 있다)"], set()
    import sync_floor

    centers, warn = sync_floor.note_centers(frame, [(float(x), float(y)) for x, y in near])
    if any("못 찾음" in w for w in warn):
        return None, warn, set()
    cut = {i for i in range(len(centers)) if any(w.startswith(f"P{i + 1}:") and "잘림" in w for w in warn)}
    return centers, warn, cut


def parse_points(text: str) -> list[tuple[float, float]]:
    """"x,y;x,y;x,y;x,y" → 4점 (그날의 기준 화면 픽셀, P1~P4 순서)."""
    pts = [tuple(float(v) for v in part.split(",")) for part in text.split(";") if part.strip()]
    if len(pts) != 4 or any(len(p) != 2 for p in pts):
        raise ValueError(f"바닥 표시는 4점을 'x,y;x,y;x,y;x,y' 로 준다 — 받은 것: {text!r}")
    return pts


def marks_h(today, base) -> np.ndarray:
    """바닥 표시 4점으로 구한 바닥 면의 호모그래피: 그날 화면 픽셀 → 기준 화면 픽셀."""
    return cv2.getPerspectiveTransform(np.float32(today), np.float32(base)).astype(float)


def _move(points, h: np.ndarray) -> list[tuple[float, float]]:
    """기준 화면의 점들 → 그날 화면 (h = 그날 화면 → 기준 화면)."""
    out = cv2.perspectiveTransform(np.float32(points).reshape(-1, 1, 2), np.linalg.inv(h)).reshape(-1, 2)
    return [(float(x), float(y)) for x, y in out]


# ---------------------------------------------------------------------- 카메라 한 대의 기준

@dataclass
class CameraSetup:
    camera: str
    frame: np.ndarray
    """그날의 기준 화면 (1920×1080)."""
    align: live_align.Alignment | None
    """그날 화면 → 그 회차 기준 화면 (배경 특징점). 못 맞췄으면 None."""
    inliers: int
    matches: int
    base: list
    """그 회차 기준 화면에서의 바닥 표시 4점."""
    expected: list | None
    """맞추기로 본, 그날 화면에서 표시가 있어야 할 자리."""
    found: list | None
    """그날 화면에서 찾은 (또는 사람이 준) 표시 4점."""
    gap: float | None
    """found 와 expected 의 가장 큰 거리 (px) — 화면 끝에 잘린 표시는 뺀다. 견줄 것이 없으면 None."""
    floor_from: str
    """바닥 지도를 무엇으로 잡았나: marks / align."""
    marks: list
    """바닥 지도에 쓰는 표시 4점 (그날 화면 픽셀)."""
    notes: list = field(default_factory=list)

    @property
    def point_h(self) -> np.ndarray:
        """바닥 위의 점을 그 회차 기준 화면으로: 그날 화면 픽셀 → 기준 화면 픽셀."""
        return marks_h(self.marks, self.base) if self.floor_from == "marks" else self.align.h

    def line(self) -> str:
        place = f"기준 화면에서 {self.align.moved:.1f}px (일치 {self.inliers}/{self.matches})" if self.align else \
            f"기준 화면에 못 맞춤 (일치 {self.inliers}/{self.matches})"
        mark = "바닥 표시 못 찾음 (검산 없음)" if self.found is None else \
            ("바닥 표시 4점 찾음" + (f", 맞춘 자리와 {self.gap:.1f}px" if self.gap is not None else ", 견줄 것 없음 (검산 없음)"))
        return f"{self.camera}: {place} · {mark} · 바닥은 {'표시' if self.floor_from == 'marks' else '맞추기'}로"

    @property
    def checked(self) -> bool:
        """맞추기와 바닥 표시가 서로 같았나 (두 근거가 맞음)."""
        return self.align is not None and self.gap is not None and self.gap <= MARK_AGREE_PX


def setup_camera(camera: str, frame: np.ndarray, ref: np.ndarray, base: list, marker: str, floor_from: str = "auto",
                 given: list | None = None) -> CameraSetup:
    """그날의 장면 한 장으로 그 카메라의 기준을 정한다. 정할 수 없으면 SystemExit (무엇을 주면 되는지 함께)."""
    frame = live_align.to_size(frame)
    got, inliers, matches = live_align.align(ref, frame, base)
    expected = _move(base, got.h) if got is not None else None
    notes: list[str] = []
    cut: set[int] = set()
    if given is not None:
        found = [(float(x), float(y)) for x, y in given]
        notes.append("표시는 사람이 준 자리")
    else:
        found, notes, cut = find_marks(frame, expected if expected is not None else base, marker)
    gap = None
    if found is not None and expected is not None:
        whole = [float(np.hypot(a[0] - b[0], a[1] - b[1])) for i, (a, b) in enumerate(zip(found, expected)) if i not in cut]
        gap = max(whole) if whole else None   # 잘린 표시는 가운데를 어림한 것 — 검산에서 뺀다
    seen = f"(일치 {inliers}/{matches})"
    if floor_from == "marks":
        if found is None:
            raise SystemExit(f"{camera}: --floor-from marks 인데 바닥 표시 4점을 못 찾음 — {'; '.join(notes) or '표시가 없다'}\n"
                             f"  그날의 기준 화면에서 표시 자리를 읽어 --mark-points {camera}=x,y;x,y;x,y;x,y 로 준다.")
        chosen = "marks"
    elif floor_from == "align":
        if got is None:
            raise SystemExit(f"{camera}: --floor-from align 인데 기준 화면에 못 맞춤 {seen} — 카메라가 다른 곳을 보고 있다.")
        chosen = "align"
    elif got is None:
        raise SystemExit(
            f"{camera}: 그 회차의 기준 화면에 못 맞춤 {seen} — 카메라가 다른 자리에 있거나 가려졌다.\n"
            "  바닥 표시가 그 회차 때와 같은 바닥 자리에 있으면 --floor-from marks 로 바닥은 잡힌다"
            + (" (표시 4점은 찾았다)" if found is not None else " (표시는 --mark-points 로 준다)") + ".\n"
            "  진열대 카메라의 선반 · 레인 구역은 그날의 기준 화면 위에 다시 그려 --lanes 로 준다.")
    elif found is None or gap is None or gap <= MARK_AGREE_PX:
        chosen = "align"   # 둘이 같으면 더 정밀한 맞추기 값을 쓴다 — 표시는 검산
    else:
        raise SystemExit(
            f"{camera}: 찾은 바닥 표시가 맞춘 자리와 {gap:.1f}px 다르다 (같다고 보는 선 {MARK_AGREE_PX:.0f}px).\n"
            "  어느 쪽이 참인지 정해 다시 실행한다:\n"
            "    --floor-from marks   표시는 그 회차 때와 같은 바닥 자리다 — 카메라를 다른 자리로 옮겼다\n"
            "    --floor-from align   표시를 다른 자리에 붙였다 (또는 표시가 아닌 것을 찾았다) — 카메라는 제자리에서 돌아가기만 했다")
    marks = found if chosen == "marks" else expected
    return CameraSetup(camera, frame, got, inliers, matches, list(base), expected, found, gap, chosen, list(marks), notes)


# ---------------------------------------------------------------------- 그날의 구역 폴더

def _norm(points) -> list[list[float]]:
    return [[round(float(x) / SIZE[0], 5), round(float(y) / SIZE[1], 5)] for x, y in points]


def moved_detail(base: dict, h: np.ndarray) -> dict:
    """진열대 카메라 구역(선반 상자 · 레인)을 그날 화면으로 옮긴다 (h = 그날 화면 → 기준 화면). 기본 구역 파일과 같은 꼴."""
    import shoot3_eval as E

    out = json.loads(json.dumps(base))
    for s in out.get("shelves", []):
        # 네 모서리(quad)를 함께 남긴다 — 실행할 때 한 번 더 옮기는데, 반듯한 상자를 다시 옮기면 상자가 커진다 (shoot3_eval.pair_detail)
        quad = E._to_clip(s.pop("quad", None) or E._rect_points(s["box"]), h, SIZE)
        s["quad"] = [[round(float(x), 6), round(float(y), 6)] for x, y in quad]
        s["box"] = E._box(quad)
        s.pop("polygon", None)
    for z in out.get("zones", []):
        z["polygon"] = [[round(float(x), 5), round(float(y), 5)] for x, y in E._to_clip(z["polygon"], h, SIZE)]
    return out


def build_zones(base_dir: Path, out_dir: Path, overview: CameraSetup, detail: CameraSetup, lanes: Path | None = None) -> Path:
    """그 회차의 구역 폴더(base_dir)에서 그날 자리의 구역 폴더(out_dir)를 만든다 — 기본 구역 폴더와 같은 꼴이라
    실행할 때 영상마다 맞추기(make_pair_zones)의 바탕이 된다."""
    import shoot3_eval as E

    base_dir, out_dir = Path(base_dir), Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    load = lambda p: yaml.safe_load(Path(p).read_text(encoding="utf-8"))
    dump = lambda p, d: Path(p).write_text(yaml.safe_dump(d, allow_unicode=True, sort_keys=False), encoding="utf-8")
    stamp = "그날의 기준 (scripts/live_setup.py) — 바닥은 {src}로 잡음. "

    floor = load(base_dir / "floor.yaml")
    if overview.align is not None:
        floor = E.pair_floor(floor, overview.align.h)
    elif floor.get("ignore_image") or floor.get("shelf_image"):
        raise SystemExit("angle1: 기준 화면에 못 맞춰 화면에 그린 구역(ignore_image · shelf_image)을 못 옮긴다 — 새 회차로 등록한다.")
    floor["calibration"]["image"] = _norm(overview.marks)
    floor["note"] = stamp.format(src="표시" if overview.floor_from == "marks" else "맞추기") + str(floor.get("note", ""))
    dump(out_dir / "floor.yaml", floor)

    if lanes is not None:
        zones = load(lanes)
        if not zones.get("zones"):
            raise SystemExit(f"--lanes {lanes}: zones(레인 구역)가 없다")
    elif detail.align is not None:
        zones = moved_detail(load(base_dir / "angle0.yaml"), detail.align.h)
    else:
        raise SystemExit("angle0: 기준 화면에 못 맞춰 선반 · 레인 구역을 못 옮긴다 — 그날의 기준 화면 위에 다시 그려 --lanes <angle0.yaml> 로 준다.")
    zones["reference"] = "live_setup"
    dump(out_dir / "angle0.yaml", zones)

    floor0 = load(base_dir / "floor_angle0.yaml")
    floor0["calibration"]["image"] = _norm(detail.marks)
    floor0["note"] = stamp.format(src="표시" if detail.floor_from == "marks" else "맞추기") + str(floor0.get("note", ""))
    dump(out_dir / "floor_angle0.yaml", floor0)
    if (base_dir / "band_map.yaml").exists():
        shutil.copyfile(base_dir / "band_map.yaml", out_dir / "band_map.yaml")
    return out_dir


# ---------------------------------------------------------------------- 확인 그림

def draw_check(frame: np.ndarray, calibration: dict | None = None, floor_zones: list | None = None,
               detail: dict | None = None, title: str = "") -> np.ndarray:
    """장면 위에 바닥 격자 · 표시 · 바닥 구역(cm) · 화면에 그린 구역(선반 상자 · 레인)을 겹친다.
    calibration = {image: 화면 비율 4점, floor: cm 4점}, floor_zones = floor.yaml 의 zones, detail = angle0.yaml 꼴."""
    import sync_floor
    from src.zones.floor import FloorMap

    img = live_align.to_size(frame).copy()
    w, h = SIZE
    if calibration and calibration.get("image"):
        fm = FloorMap("check", calibration["image"], calibration["floor"])
        img = sync_floor.draw_grid(img, fm, [(x * w, y * h) for x, y in calibration["image"]])
        for zone in floor_zones or []:
            poly = [tuple(map(float, p)) for p in zone["polygon"]]
            pts = []
            for a, b in zip(poly, poly[1:] + poly[:1]):
                for t in np.linspace(0, 1, 20, endpoint=False):
                    fx, fy = a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])
                    if fm.image_side_ok(fx, fy):
                        u, v = fm.to_image(fx, fy)
                        if -1 < u < 2 and -1 < v < 2:
                            pts.append((int(u * w), int(v * h)))
            if len(pts) >= 3:
                cv2.polylines(img, [np.int32(pts)], True, (0, 220, 0), 2, cv2.LINE_AA)
                cx, cy = np.int32(pts).mean(axis=0)
                cv2.putText(img, str(zone.get("name", "")), (int(cx) - 30, int(cy)), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 220, 0), 2)
    for s in (detail or {}).get("shelves", []):
        x1, y1, x2, y2 = s["box"]
        cv2.rectangle(img, (int(x1 * w), int(y1 * h)), (int(x2 * w), int(y2 * h)), (0, 255, 255), 2)
    for z in (detail or {}).get("zones", []):
        pts = np.int32([[x * w, y * h] for x, y in z["polygon"]])
        cv2.polylines(img, [pts], True, (255, 0, 255), 2, cv2.LINE_AA)
        cv2.putText(img, str(z.get("name", "")), (int(pts[:, 0].min()), int(pts[:, 1].min()) - 6), cv2.FONT_HERSHEY_SIMPLEX,
                    0.6, (255, 0, 255), 2)
    if title:
        cv2.putText(img, title, (20, 40), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 0, 255), 2)
    return img


def check_images(zones_dir: Path, frames: dict, paired: bool = False) -> dict:
    """구역 폴더의 파일로 두 카메라의 확인 그림을 만든다. paired = 영상마다 맞춘 폴더 (angle0.yaml 안에 floor_calibration)."""
    load = lambda p: yaml.safe_load(Path(p).read_text(encoding="utf-8"))
    floor, detail = load(Path(zones_dir) / "floor.yaml"), load(Path(zones_dir) / "angle0.yaml")
    cal0 = detail.get("floor_calibration") if paired else load(Path(zones_dir) / "floor_angle0.yaml").get("calibration")
    return {"angle1": draw_check(frames["angle1"], floor.get("calibration"), floor.get("zones"), None, "angle1"),
            "angle0": draw_check(frames["angle0"], cal0, None, detail, "angle0")}


# ---------------------------------------------------------------------- 저장 · 읽기

def save_setup(folder: Path, shoot: int, setups: dict, sources: dict, zones: Path) -> Path:
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    cams = {}
    for cam, s in setups.items():
        live_align.write_image(folder / f"{cam}.png", s.frame)
        cams[cam] = {
            "floor_from": s.floor_from, "checked": s.checked, "marks": [[round(x, 2), round(y, 2)] for x, y in s.marks],
            "found": None if s.found is None else [[round(x, 2), round(y, 2)] for x, y in s.found],
            "gap_px": None if s.gap is None else round(s.gap, 2),
            "aligned": s.align is not None, "moved_px": None if s.align is None else round(s.align.moved, 2),
            "inliers": s.inliers, "matches": s.matches,
            "point_h": [float(v) for v in s.point_h.ravel()], "notes": s.notes, "source": str(sources.get(cam, ""))}
    data = {"shoot": shoot, "made": time.strftime("%Y-%m-%d %H:%M:%S"), "zones": str(Path(zones).relative_to(folder)),
            "cameras": cams}
    (folder / "setup.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    for cam, img in check_images(zones, {c: s.frame for c, s in setups.items()}).items():
        live_align.write_image(folder / f"check_{cam}.jpg", img)
    return folder


def resolve(name: str, home: Path | None = None) -> Path:
    """--setup 값 → 폴더. latest = 마지막에 잡은 기준, 이름만 주면 outputs/live_setup/<이름>."""
    home = home or HOME
    if name == "latest":
        mark = home / "latest.txt"
        if not mark.exists():
            raise SystemExit(f"잡아 둔 기준이 없다 ({mark}) — 먼저 scripts/live_setup.py 를 돌린다.")
        name = mark.read_text(encoding="utf-8").strip()
    path = Path(name).expanduser()
    if not (path / "setup.json").exists():
        path = home / name
    if not (path / "setup.json").exists():
        raise SystemExit(f"기준 폴더가 아니다: {name} (setup.json 이 없다)")
    return path


def load_setup(folder: Path) -> dict:
    """setup.json + 구역 폴더 · 기준 화면 경로 · 바닥 점 호모그래피(3×3)."""
    folder = Path(folder)
    data = json.loads((folder / "setup.json").read_text(encoding="utf-8"))
    data["folder"], data["zones"] = folder, folder / data["zones"]
    for cam in data["cameras"].values():
        cam["point_h"] = np.array(cam["point_h"], float).reshape(3, 3)
        cam["marks"] = [tuple(p) for p in cam["marks"]]
    return data


def run(shoot: int, sources: dict, name: str | None = None, seconds: float = 2.0, floor_from: str = "auto",
        points: dict | None = None, lanes: Path | None = None, reference: Path | None = None, home: Path | None = None,
        report=print, grabber=None) -> Path:
    """두 카메라의 기준을 잡아 폴더에 남긴다 → 그 폴더. grabber = (입력, 초) → 장면 (시험에서 가짜를 넣는다)."""
    import shoots

    s = shoots.get(shoot)
    home = home or HOME
    ref_dir = Path(reference).expanduser() if reference else ROOT / "outputs" / "live_ref" / f"shoot{shoot}"
    setups = {}
    for cam, video_dir in (("angle1", s.angle1), ("angle0", s.angle0)):
        ref = live_align.reference_frame(ref_dir, cam, video_dir / "area_setting.mp4")
        frame = (grabber or grab)(sources[cam], seconds)
        if frame is None:
            raise SystemExit(f"{cam}: 입력에서 장면을 못 읽음 — {sources[cam]}")
        size = (frame.shape[1], frame.shape[0])
        if abs(size[0] / size[1] - SIZE[0] / SIZE[1]) > 0.01:
            report(f"  주의: {cam} 장면이 {size[0]}x{size[1]} — 기준 화면과 가로세로 비가 다르다")
        setups[cam] = setup_camera(cam, frame, ref, base_marks(s.zones, cam), s.marker, floor_from, (points or {}).get(cam))
        report(setups[cam].line())
        for note in setups[cam].notes:
            report(f"    {note}")
    folder = home / (name or time.strftime("%Y%m%d-%H%M%S"))
    zones = build_zones(s.zones, folder / "zones", setups["angle1"], setups["angle0"], lanes)
    save_setup(folder, shoot, setups, sources, zones)
    home.mkdir(parents=True, exist_ok=True)
    (home / "latest.txt").write_text(folder.name if folder.parent == home else str(folder), encoding="utf-8")
    report(f"기준을 잡았다: {folder}")
    report(f"  확인 그림 check_angle1.jpg · check_angle0.jpg — 격자 · 구역이 바닥 · 선반 자리에 놓였는지 보고 시작한다.")
    report(f"  실행: python scripts/live_run.py --setup latest --camera angle1=… --camera angle0=…")
    return folder


def main() -> int:
    import shoots

    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--camera", action="append", default=[], metavar="이름=입력", required=True,
                    help="angle1=<매장 카메라> · angle0=<진열대 카메라> (rtsp 주소, USB 번호, 영상 파일). 둘 다 준다")
    ap.add_argument("--shoot", type=int, choices=sorted(shoots.SHOOTS), default=4,
                    help="어느 촬영 회차의 구역 · 바닥 표시 자리를 바탕으로 (기본 4)")
    ap.add_argument("--name", help="기준의 이름 (기본: 지금 시각)")
    ap.add_argument("--seconds", type=float, default=2.0, help="가운데값 장면을 만들 시간 (기본 2초, 0 = 첫 장면 그대로)")
    ap.add_argument("--floor-from", choices=["auto", "marks", "align"], default="auto",
                    help="바닥 지도를 무엇으로: marks = 바닥 표시, align = 기준 화면 맞추기, auto = 둘이 같을 때 표시 (기본)")
    ap.add_argument("--mark-points", action="append", default=[], metavar="이름=x,y;x,y;x,y;x,y",
                    help="바닥 표시 4점을 직접 준다 (그날의 기준 화면 픽셀, P1~P4 순서) — 흰 테이프이거나 스스로 못 찾을 때")
    ap.add_argument("--lanes", help="그날의 기준 화면 위에 다시 그린 진열대 카메라 구역 파일 (angle0.yaml 꼴) — 기준 화면에 못 맞출 때")
    ap.add_argument("--reference", metavar="폴더", help="그 회차의 기준 화면 폴더 (<카메라>.png). 기본 outputs/live_ref/shoot<N>")
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    given = dict(spec.partition("=")[::2] for spec in args.camera)
    for cam in CAMERAS:
        if not given.get(cam):
            ap.error(f"--camera {cam}=<입력> 이 없다 (angle1 = 매장 카메라, angle0 = 진열대 카메라)")
    points = {cam: parse_points(text) for cam, _, text in (spec.partition("=") for spec in args.mark_points)}
    run(args.shoot, given, args.name, args.seconds, args.floor_from, points, Path(args.lanes) if args.lanes else None, args.reference)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
