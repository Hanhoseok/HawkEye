"""촬영 회차별 경로 · 값 — 한 곳.

회차마다 달라지는 것 (영상 폴더 · 구역 폴더 · 라벨 폴더 · 기준 기록 · 바닥 표시 · 그 카메라 자리에 맞춘 값) 을 여기에 둔다.
판정 규칙 값은 여기가 아니라 `src/core/profile.py` — 이 파일은 그 규칙에 넘길 '자리 값' (site) 만 준다.

3 · 4 · 5차 (SHOOTS) 는 같은 매장 · 같은 방식이고 카메라 자리와 날짜만 다르다: 두 카메라 모두 <짝>.mp4, area_setting 장면 기준 구역,
영상마다 카메라 맞추기, 상품 모델 기록. 2차는 옛 방식이다 (구역 고정 · 일반 탐지 모델 기록 · 영상 이름 규칙이 달라
scripts/sync_pair.py 가 따로 읽는다) — 경로만 아래 FIRST_DUAL 에 둔다.

    3차 2026-11-11  source/2(angle0) · 2(angle1)   바닥 표시 = 노란 메모지 4장 (64×74cm 로 가정)
    4차 2026-11-19  source/3(angle0) · 3(angle1)   바닥 표시 = 흰 테이프 4장. 실측값이 없어 3차 바닥 좌표로 옮겨 씀
                    (3차 구역 cm 를 그대로 쓴다). 실제 결제 로그 · 센서 로그가 있다 (source/sensor_payment_log).
    5차 2026-12-02  source/4(angle0) · 4(angle1)   바닥 표시 = 노란 메모지 4장 (3차와 다른 자리). 4차처럼 3차 바닥 좌표로 옮겨 씀.
                    센서 로그는 서버 중계본(JSONL)에 있고 결제 로그는 아직 없다 — 영상만 판정부터.
"""
from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.profile import Site  # noqa: E402

SOURCE = ROOT.parent.parent / "source"
LANE_KIND = {"L1": "cantata", "L2": "donggwaru", "L3": "applecider"}
"""센서 레인 → 그 레인의 상품 종류 (상품 탐지 모델의 이름). 3차 · 4차 진열이 같다."""
UNIT_G = {"card": 45.0, "bottle": 520.0, "box": 160.0}
"""무게 센서 칸 → 물건 하나 무게 가정값 (실측 아님). 2차의 가짜 센서 기록 (scripts/fake_sensor.py) 만 무게로 온다."""
NO_SENSOR = "센서 로그는 4 · 5차에만 해당한다 — {shoot}차는 센서 없이 판정한다 (사용자 2026-11-27, 후속 84)"


@dataclass(frozen=True)
class Shoot:
    number: int
    date: str
    angle0: Path
    """선반 카메라 영상 폴더."""
    angle1: Path
    """전체 카메라 영상 폴더."""
    zones: Path
    labels: Path
    sync_out: Path
    """카메라 맞추기(register) · 소리 시차 · 발 캐시 · 확인 그림 (outputs/ 아래, 저장소에 없음)."""
    marker: str
    """바닥 표시 색: yellow(메모지) / white(테이프)."""
    rough: dict = field(default_factory=dict)
    """표시 P1~P4 의 대략 화면 위치 (1920×1080 픽셀). P1 문 쪽·가구 쪽, P2 문 쪽·방 쪽, P3 안쪽·가구 쪽, P4 안쪽·방 쪽."""
    floor_cm: tuple = ()
    """표시 P1~P4 의 바닥 cm."""
    count_source: str = "overview"
    """선반 방문의 개수를 어느 카메라에서 (fusion.count_source): overview = 전체 카메라가 센 개수, shelf = 선반 카메라의 선반 지도.
    **카메라 자리에 맞춘 값** — 카메라를 옮기면 정상(N) 영상으로 다시 고른다 (scripts/diagnose/count_source_check.py)."""
    top_merge: float = 0.0
    """선반 지도가 같은 물건의 상자를 윗변 거리로 묶는 기준 (shelves.top_merge, 0 = 예전대로 가운데 거리).
    **카메라 자리 · 진열에 맞춘 값** — 4차 0.18: 정상(N) 영상의 상자 윗변 거리 분포에서 골짜기(0.12~0.20)를 골랐다. 다만 켤지 말지는
    정상 영상만으로는 못 갈랐다 (선반 지도가 맞은 정상 영상 11 / 13 → 11 / 13: N10-1 맞아짐 · N04 틀려짐). 42편 판정 점수가 올라서 켰다 (후속 61).
    3차는 꺼 둔다 (켜면 선반 지도가 맞는 영상 34 → 30 / 39)."""
    sensor: bool = False
    """센서 로그를 판정에 넣을 수 있는 회차인가. **4 · 5차** (3차는 뺀다 — 사용자 2026-11-27, 후속 84 "센서로그는 4차에만 해당".
    그 뒤에 찍은 5차는 센서 로그가 결제 로그와 맞아 넣는다, 후속 89).
    3차의 labels/store01_shoot3/sensor/ 는 라벨 도구의 기록으로 남아 있지만 판정 · 점수 · 회귀 검사 · 분석 도구에는 안 쓴다."""
    sensor_lanes: tuple = ("L1", "L2")
    """판정(--sensor)에 쓰는 센서 레인 (sensor 가 True 인 회차만 뜻이 있다) — 결제 기록과 맞는 레인만 (scripts/diagnose/log_balance.py).
    4차 L3 는 못 믿어 뺀다 (한계 F-8 · 4차 count_source_check). 5차는 세 레인 모두 정상 · 복합 31편이 결제 기록과 같고 절도 10편 모두
    결제 안 된 물건이 남는다. 쓰는 레인의 '기록 없음'은 '꺼냄 없음'으로도 읽히므로(fusion.sensor_other_agree, 후속 89) 못 믿는 레인을
    넣으면 안 된다."""

    def video(self, pair: str) -> tuple[Path, Path]:
        """(선반 카메라 파일, 전체 카메라 파일)."""
        return self.angle0 / f"{pair}.mp4", self.angle1 / f"{pair}.mp4"

    def pairs(self) -> list[str]:
        return sorted(p.stem for p in self.angle1.glob("*.mp4")
                      if p.stem != "area_setting" and (self.angle0 / p.name).exists())


SHOOTS = {
    3: Shoot(3, "2026-11-11", SOURCE / "2(angle0)", SOURCE / "2(angle1)",
             ROOT / "zones" / "store01_shoot3", ROOT / "labels" / "store01_shoot3", ROOT / "outputs" / "sync_floor",
             "yellow",
             {"angle0": [(432, 820), (349, 1025), (1135, 785), (1213, 1037)],
              "angle1": [(1125, 604), (942, 604), (1192, 1070), (847, 1068)]},
             ((0.0, 0.0), (64.0, 0.0), (0.0, 74.0), (64.0, 74.0))),
    4: Shoot(4, "2026-11-19", SOURCE / "3(angle0)", SOURCE / "3(angle1)",
             ROOT / "zones" / "store01_shoot4", ROOT / "labels" / "store01_shoot4", ROOT / "outputs" / "sync_floor_shoot4",
             "white",
             {"angle0": [(322, 833), (245, 1024), (1094, 755), (1153, 905)],
              "angle1": [(1011, 602), (883, 607), (1064, 1034), (868, 1042)]},
             # 테이프의 바닥 cm = 3차 바닥 좌표로 옮긴 값. 3차와 4차 선반 카메라 area_setting 의 바닥 무늬(타일 줄눈)를 특징점으로 맞춰
             # (일치 81/102) 테이프 자리를 3차 화면으로 옮기고 3차 바닥 지도로 cm 를 읽었다. 전체 카메라로 검산: 몇 픽셀 안.
             ((30.8, -11.5), (86.1, -10.6), (11.4, 71.3), (52.8, 72.7)),
             # 4차 자리에서는 전체 카메라가 칸타타 2개 중 1개만 보고 종류를 섞어 본다 — 선반 지도가 맞았다 (정상 영상으로 고름, 후속 61)
             count_source="shelf", top_merge=0.18, sensor=True),
    5: Shoot(5, "2026-12-02", SOURCE / "4(angle0)", SOURCE / "4(angle1)",
             ROOT / "zones" / "store01_shoot5", ROOT / "labels" / "store01_shoot5", ROOT / "outputs" / "sync_floor_shoot5",
             "yellow",
             {"angle0": [(205, 822), (155, 1035), (1218, 783), (1300, 938)],
              "angle1": [(1065, 392), (915, 410), (1133, 1040), (897, 1045)]},
             # 메모지의 바닥 cm = 3차 바닥 좌표로 옮긴 값 (4차와 같은 방법). 5차와 3차 area_setting 의 바닥 무늬를 특징점으로 맞춰
             # 메모지 자리를 3차 화면으로 옮기고 3차 바닥 지도로 cm 를 읽었다. 두 카메라에서 따로 구했고(선반 일치 79/115, 전체 180/417)
             # 잘리지 않은 메모지 P1 · P3 은 두 값이 2cm 안에서 같다. 화면 아래 끝에 잘린 메모지(선반 카메라의 P2, 전체 카메라의 P4)는
             # 7 ~ 10cm 달라 네 점 모두 두 값의 평균을 쓴다. 타일이 되풀이돼 바닥만 가리고 맞추면 어긋난 답이 나온다 — 두 카메라 값이
             # 서로 맞는지로 걸렀다. 실측이 아니다.
             ((-2.1, -16.8), (65.0, -6.0), (-2.6, 89.3), (41.6, 91.7)),
             # 개수를 어느 카메라에서 셀지 · 선반 지도 묶기는 정답(주문 · 집기 기록)이 생기면 정상(N) 영상으로 고른다
             # (scripts/diagnose/count_source_check.py). 2026-12-02 결제 · 센서 기록이 생겨 돌려 봤다: 정상 13편 중 선반 지도 9 · 전체 카메라 2 가
             # 맞다. 다만 5차는 세 레인 모두 센서를 써서 카메라는 '센서보다 더 본 것'만 보탠다 — 이 절차를 만들 때(4차, L3 를 카메라가 셈)와
             # 쓰임이 다르고, shelf 로 바꾸면 센서 + 결제 판정이 38 → 36 / 41 이다 (선반 지도가 애플사이다를 하나 더 셈: N08-2 · N09).
             # 아직 안 바꿨다 — 사용자가 정한다 (후속 89).
             sensor=True, sensor_lanes=("L1", "L2", "L3")),
}
LATEST = max(SHOOTS)

FIRST_DUAL = 2
"""2차 — 두 카메라로 찍은 첫 회차. 옛 방식이라 SHOOTS 에 없다 (구역 고정 · 일반 탐지 모델 기록)."""
RECORDS = {2: "dual_eval_pose3", 3: "dual_eval_shoot3_prod", 4: "dual_eval_shoot4", 5: "dual_eval_shoot5"}
"""회차의 기준 기록 폴더 (outputs/ 아래) — 평가 · 회귀 검사 · 분석 도구가 이것을 읽는다.
3차부터는 상품 모델 기록이다 (후속 56). 일반 탐지 모델로 만든 3차의 옛 기록은 outputs/dual_eval_shoot3."""
ALL = tuple(sorted(RECORDS))
"""평가할 수 있는 회차 (2차 포함)."""


def get(number: int) -> Shoot:
    if number not in SHOOTS:
        raise ValueError(f"촬영 회차 {number} 는 없다 — {sorted(SHOOTS)} 중 하나")
    return SHOOTS[number]


def per_clip(number: int) -> bool:
    """3차부터의 방식인가: 영상마다 구역을 옮기고 · 실제 장면 시각을 읽고 · 상품 모델 기록을 쓴다."""
    return number in SHOOTS


def zones(number: int) -> Path:
    """그 회차의 기본 구역 폴더 (floor.yaml · angle0.yaml)."""
    return SHOOTS[number].zones if per_clip(number) else ROOT / "zones" / "store01_dual"


def labels(number: int) -> Path:
    """그 회차의 라벨 폴더 (정답표 · 시차 · 결제 · 센서)."""
    return SHOOTS[number].labels if per_clip(number) else ROOT / "labels" / "store01_dual"


def records(number: int) -> Path:
    """그 회차의 기준 기록 폴더."""
    return ROOT / "outputs" / RECORDS[number]


def judge_file(number: int) -> Path:
    """분석 도구의 수치 조정에서 적용한 판정 값 — 그 촬영의 카메라 자리에 맞춘 것이라 회차마다 따로 둔다."""
    return ROOT / "configs" / f"{labels(number).name}_judge.yaml"


def site(number: int) -> Site:
    """판정 규칙 (src/core/profile.py) 에 넘길 그 회차의 자리 값."""
    if not per_clip(number):
        return Site(products=False, sensor_unit_g=UNIT_G)
    s = SHOOTS[number]
    return Site(products=True, count_source=s.count_source, top_merge=s.top_merge, lane_kind=LANE_KIND, sensor_unit_g=UNIT_G)
