"""최종 판정 규칙 값 (src/core/profile.py) — 평가 · 실시간 · 분석 도구가 함께 쓰는 한 곳."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import shoots  # noqa: E402
from src.core import profile  # noqa: E402
from src.core.config import AppConfig  # noqa: E402


def rules(shoot: int) -> AppConfig:
    cfg = AppConfig()
    profile.apply_rules(cfg, shoots.site(shoot))
    return cfg


def test_rules_that_hold_at_every_site_are_set_for_every_shoot():
    for shoot in shoots.ALL:
        cfg = rules(shoot)
        assert cfg.zones.foot_point == "ankle" and cfg.identity.one_box_per_identity and cfg.fusion.swap_repair
        assert cfg.risk.payment_mode == "dwell" and cfg.risk.exit_hold_seconds == 5.0
        assert cfg.risk.inside_zones == ["shelf", "counter", "aisle"]


def test_product_rules_are_only_for_sites_with_product_records():
    old, new = rules(2), rules(5)
    assert not shoots.site(2).products and shoots.site(5).products
    assert old.fusion.position_mode != "floor" and not old.fusion.item_tracks and not old.fusion.sensor_kinds
    assert new.fusion.position_mode == "floor" and new.fusion.item_tracks and new.fusion.handover
    assert new.fusion.sensor_kinds == shoots.LANE_KIND and new.fusion.sensor_lag_seconds == profile.SENSOR_LAG_SECONDS
    assert new.shelves.model_path == profile.PRODUCT_MODEL


def test_site_values_come_from_the_shoot_table():
    assert rules(3).fusion.count_source == "overview" and rules(4).fusion.count_source == "shelf"
    assert rules(4).shelves.top_merge == shoots.get(4).top_merge and rules(3).shelves.top_merge == 0.0


def test_inputs_keep_only_the_used_lanes_and_switch_payment_rules():
    cfg = rules(5)
    profile.apply_inputs(cfg, shoots.site(5), sensor=True, payments=False, lanes=("L1", "L2"))
    assert set(cfg.fusion.sensor_kinds) == {"L1", "L2"} and cfg.risk.payment_mode == "dwell"
    assert not cfg.risk.share_surplus_payments
    cfg = rules(5)
    profile.apply_inputs(cfg, shoots.site(5), sensor=False, payments=True)
    assert cfg.fusion.sensor_kinds == {} and cfg.risk.payment_mode == "feed"
    assert cfg.risk.share_surplus_payments and cfg.risk.partial_payment_alert


def test_inputs_leave_a_value_set_for_this_run_alone_and_skip_surplus_rules_without_product_records():
    cfg = rules(5)
    cfg.risk.share_surplus_payments = False       # --set risk.share_surplus_payments=false
    profile.apply_inputs(cfg, shoots.site(5), sensor=False, payments=True, keep=frozenset({"risk.share_surplus_payments"}))
    assert not cfg.risk.share_surplus_payments and cfg.risk.partial_payment_alert
    cfg = rules(2)
    profile.apply_inputs(cfg, shoots.site(2), sensor=False, payments=True)
    assert cfg.risk.payment_mode == "feed" and not cfg.risk.share_surplus_payments and not cfg.risk.partial_payment_alert


def test_shoot_table_gives_every_path_of_a_shoot():
    assert shoots.zones(2).name == shoots.labels(2).name == "store01_dual" and shoots.judge_file(2).name == "store01_dual_judge.yaml"
    assert shoots.zones(5) == shoots.get(5).zones and shoots.judge_file(5).name == "store01_shoot5_judge.yaml"
    assert shoots.records(3).name == "dual_eval_shoot3_prod" and not shoots.per_clip(2) and shoots.per_clip(3)
