"""최종 판정이 쓰는 규칙 값 — 한 곳.

`config.py` 의 기본값은 한 카메라 흐름과 옛 실험이 쓰는 값이다. 두 카메라 판정은 그 위에 이 파일의 값을 얹는다.
평가 (`scripts/dual_eval.py`) · 실시간 (`scripts/live_run.py` · `live_sim.py`) · 분석 도구 (`workbench/`) 가 모두 여기를 거친다.

값을 얹는 차례 (뒤가 앞을 덮는다):

    1. config.py 기본값 → config.yaml
    2. apply_rules (이 파일) — 규칙 값 + 그 자리의 값 (Site)
    3. apply_inputs (이 파일) — 센서 로그 · 결제 로그를 쓰는지에 따라
    4. configs/store01_shoot<N>_judge.yaml — 분석 도구의 수치 조정에서 적용한 값
    5. --set 절.키=값 — 이번 실행만

규칙 값 (어느 자리에서도 같은 것) 과 자리 값 (카메라 자리 · 진열마다 다시 정하는 것, Site) 을 갈라 둔다.
값마다 붙은 '후속 N' 은 `docs/multiview-progress.md` 의 그 절 — 왜 그 값인지와 잰 결과가 거기 있다.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .config import AppConfig, InteractionConfig

PRODUCT_MODEL = "training/products/handoff/products-model-v2/yolov8n_1280_v2.pt"
"""상품 탐지 모델 (3종). 저장소에 없다 — 기록을 새로 만들 때 · 실시간에만 필요하고 저장된 기록의 판정에는 필요 없다."""

STRIDE = {"angle1": 4, "angle0": 2}
"""몇 장에 한 장을 볼지 — 60fps 매장 카메라는 4장에 1장, 30fps 진열대 카메라는 2장에 1장. 둘 다 초당 15장."""

EDGE_SIDES = {"angle1": ["left", "right", "bottom"], "angle0": ["left", "top", "right"]}
"""가장자리 규칙을 적용할 변 — 화각 때문에 늘 잘리는 변 (매장 카메라 위쪽 머리, 진열대 카메라 아래쪽 발) 은 뺀다 (한계 C-18)."""

OVERVIEW_DETECTOR = "yolo-pose"
"""매장 카메라의 사람 탐지 모델 — 발목 발 점에 관절이 필요하다 (진열대 카메라는 늘 yolo-pose)."""

SENSOR_LAG_SECONDS = 3.0
"""센서 기록이 꺼냄보다 늦게 오는 시간. 정상 영상에서 잰 가장 큰 늦음이 4차 2.1초 (N04) — 센서 시각이 초 단위라 1초를 더했다."""


@dataclass(frozen=True)
class Site:
    """카메라 자리 · 진열마다 다시 정하는 값 — 규칙이 아니라 그 매장 · 그날 자리의 사실. 회차별 값은 `scripts/shoots.py`."""

    products: bool = True
    """상품 모델로 만든 기록인가 (3차부터). False = 2차 — 일반 탐지 모델 기록이라 개수 · 든 사람 규칙을 못 켠다 (한계 D-1)."""
    count_source: str = "overview"
    """선반 방문의 개수를 어느 카메라에서: overview = 매장 카메라가 센 개수, shelf = 진열대 카메라의 선반 지도."""
    top_merge: float = 0.0
    """선반 지도가 같은 물건의 상자를 윗변 거리로 묶는 기준 (0 = 가운데 거리)."""
    lane_kind: dict = field(default_factory=dict)
    """센서 레인 → 그 레인의 상품 종류."""
    sensor_unit_g: dict = field(default_factory=dict)
    """무게 센서 칸 → 한 개 무게 (2차의 가짜 센서 기록만 쓴다. 3차부터는 센서가 개수를 준다)."""


def apply_rules(cfg: AppConfig, site: Site) -> None:
    """두 카메라 판정의 규칙 값을 cfg 에 얹는다."""
    identity, fusion, risk = cfg.identity, cfg.fusion, cfg.risk

    # ── 사람 · 신원
    identity.track_gap_recheck_seconds = 1.0     # 끊겼다 되살아난 추적 번호는 신원을 다시 판정 (한계 C-22)
    identity.one_box_per_identity = True         # 한 장면에 같은 신원은 상자 하나만 (후속 48)
    identity.late_merge_overlap_seconds = 1.0    # 출구 쪽에서 사라졌다 다시 나타난 사람 — 1초 미만 함께 보인 것은 봐주고
    identity.late_merge_threshold = 0.8          #   생김새 0.8 로 나중에 합친다 (후속 31)
    cfg.zones.foot_point = "ankle"               # 바닥 구역 판단의 발 점 = 발목 (한계 B-15)

    # ── 두 화면 짝
    fusion.keep_bonus_recent_only = True         # 직전 짝 가산점은 바로 앞 조각의 짝에게만 (후속 44)
    fusion.swap_repair = True                    # 매장 카메라가 두 사람의 번호를 뒤바꾼 것을 진열대 카메라로 되돌린다 (후속 49)
    fusion.swap_since_confusion = True           #   헷갈리기 시작한 때부터 바꿔 읽는다 (후속 68)
    fusion.swap_ask_detail = True                #   합쳐졌던 상자가 다시 생긴 순간 진열대 카메라에 묻는다 (후속 69)

    # ── 손님 · 나감
    risk.payment_mode = "dwell"                  # 결제 기록이 없을 때: 계산대 체류 = 결제. 결제 로그를 쓰면 apply_inputs 가 바꾼다
    risk.inside_zones = ["shelf", "counter", "aisle"]   # 매장 안 바닥에 1초 이상 들어온 사람만 손님 (한계 C-20)
    risk.inside_seconds = 1.0
    risk.inside_excludes_exit = True             # 문 구역 안이면 통로와 겹쳐도 매장 안이 아니다 (후속 29)
    risk.exit_end_at_edge_only = False           # 영상 끝에 출구 구역 안이면 나가는 중 — 화면 끝 조건을 끈다 (후속 23 · 25)
    risk.exit_hold_seconds = 5.0                 # 나감 경보를 5초 보류 — 그 안에 돌아오면 버린다 (후속 33)
    risk.return_cover_ignore = 0.8               # 다시 보인 상자가 다른 손님 상자를 80% 넘게 덮으면 돌아온 게 아니다 (후속 61)

    fusion.sensor_unit_g = dict(site.sensor_unit_g)

    if site.products:
        _product_rules(cfg, site)


def _product_rules(cfg: AppConfig, site: Site) -> None:
    """상품 모델 기록이 있는 자리 (3차부터) 의 규칙 — 최종 판정 흐름: 상품 모델 기록 + 센서 로그 + 결제 로그 (후속 56)."""
    identity, fusion = cfg.identity, cfg.fusion

    # ── 두 화면 짝: 진열대 카메라에도 바닥 지도가 있다
    fusion.position_mode = "floor"               # 두 화면 짝을 바닥 위 거리로 (후속 39). 2차는 띠 한 줄
    fusion.link_customers_only = True            # 매장 안 바닥을 밟은 신원만 짝 후보 (후속 43)
    identity.nested_hold_overlap = 0.7           # 신원이 있는 상자에 포개진 상자는 새 신원을 보류하되
    identity.nested_pose_gap = 0.5               #   관절이 멀면 (다른 사람) 보류하지 않는다 (후속 45 · 46 · 105)

    # ── 상품을 세는 법
    cfg.shelves.model_path = PRODUCT_MODEL       # 선반 물건 탐지 = 상품 모델 (후속 50)
    cfg.shelves.top_merge = site.top_merge
    fusion.overview_count = True                 # 선반 방문의 개수 = 매장 카메라가 센 상품 개수 (후속 54)
    fusion.overview_owner = True                 # 주인을 못 정한 방문의 주인 = 그 상품을 먼저 든 사람 (후속 55)
    fusion.overview_instant = True               # 손에 든 것을 보면 바로 센다 (후속 59)
    fusion.hold_per_run = True                   # 든 구간마다 따진다 (후속 72) — item_tracks 가 켜져 있으면 그쪽이 대신한다
    fusion.item_tracks = True                    # 손에 든 것을 물건 단위로 센다 — 선반에서 나온 상자만 상품 (후속 73)
    fusion.item_tracks_detail = True             # 진열대 카메라의 상품 상자도 같은 장부에 (후속 74)
    fusion.holder_over_owner = True              # 다른 손님이 먼저 든 상품은 그 손님에게 나눈다 (후속 71)
    fusion.handover = True                       # 손님끼리 건넨 것을 장부에 넣는다 (후속 70)
    fusion.count_source = site.count_source
    fusion.slot_evidence = False                 # 상품 모델이 진열 상품을 다 안다 — 칸 그림 비교는 방문에 안 붙인다 (후속 61)
    fusion.shelf_kind_check = True               # 선반에 놓인 물건의 종류 검사 (후속 97)

    # ── 센서 로그: 센서 레인의 종류는 센서 개수, 센서 없는 종류는 카메라 개수 (후속 61)
    fusion.sensor_kinds = dict(site.lane_kind)   # 쓰는 레인만 남기는 것은 apply_inputs
    fusion.sensor_lag_seconds = SENSOR_LAG_SECONDS
    fusion.sensor_other_agree = True             # 센서와 다른 카메라가 같은 순변화면 카메라가 더 본 것을 안 센다 (후속 89)
    fusion.sensor_kind_swap = True               # 센서가 B 를, 카메라가 A 를 더 봤고 다른 카메라가 A 를 안 봤으면 같은 물건 (후속 89)
    fusion.sensor_instant = True                 # 센서 기록이 온 순간 장부에 먼저 넣는다 (후속 95)
    fusion.lane_kind_check = True                # 센서 레인에 다른 상품이 놓이면 그 종류는 카메라로 (후속 96)


def detail_interaction(base: InteractionConfig) -> InteractionConfig:
    """진열대 카메라의 손 뻗기 = 손목이 칸 (SHELF 구역) 안에 0.3초 이상."""
    return InteractionConfig(**{**base.__dict__, "signal": "hand", "min_seconds": 0.3, "hand_conf": 0.3})


def apply_inputs(cfg: AppConfig, site: Site, *, sensor: bool, payments: bool,
                 lanes: tuple[str, ...] | None = None, keep: frozenset[str] = frozenset()) -> None:
    """센서 로그 · 결제 로그를 쓰는지에 따라 달라지는 값. 평가의 --sensor · --payments 와 실시간 입력이 같은 길을 탄다.

    - 센서: 쓰는 레인 (lanes, None = 모두) 의 종류만 센서 개수로 센다. 안 쓰면 모든 종류를 카메라가 센다.
      못 믿는 레인을 넣으면 그 레인의 '기록 없음' 이 '꺼냄 없음' 으로 읽힌다 (sensor_other_agree, 후속 89).
    - 결제: 결제 기록이 들어오면 계산대 체류 규칙을 끈다. 상품 모델 기록이면 개수를 믿을 수 있으니 남는 결제를 다른 손님의
      모자란 결제에 나누고, 그러고도 모자라면 경보 (후속 61). 2차는 집은 것을 자주 놓쳐 가짜 남는 결제가 생긴다 — 안 켠다.
    - keep: 이번 실행에서 --set 으로 따로 정한 `절.키` — 그 값은 건드리지 않는다.
    """
    cfg.fusion.sensor_kinds = {lane: kind for lane, kind in cfg.fusion.sensor_kinds.items()
                               if sensor and (lanes is None or lane in lanes)}
    if not payments:
        return
    cfg.risk.payment_mode = "feed"
    if site.products:
        if "risk.share_surplus_payments" not in keep:
            cfg.risk.share_surplus_payments = True
        if "risk.partial_payment_alert" not in keep:
            cfg.risk.partial_payment_alert = True
