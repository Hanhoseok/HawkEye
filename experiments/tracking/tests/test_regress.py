"""회귀 검사 스크립트의 비교·기준 쓰기 규칙 (scripts/regress.py) — 판정은 돌리지 않는다."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import regress  # noqa: E402


def row(pair, correct=True, verdicts=("CLEAR",), people=1, people_ok=True, no_verdict=False):
    return {"pair": pair, "correct": correct, "verdicts": list(verdicts), "people": people, "people_ok": people_ok,
            "no_verdict": no_verdict}


BASE = [row("N1"), row("C1", correct=False, verdicts=("HIGH_RISK",)), row("T1", verdicts=("HIGH_RISK",)),
        row("C2", people=3, people_ok=False)]


def test_same_result_passes():
    d = regress.compare(BASE, [dict(r) for r in BASE])
    assert not any(d[k] for k in ("better", "worse", "people_worse", "changed", "missing", "extra"))
    assert d["score"] == (3, 3) and regress.exit_code([d], False) == 0


def test_better_and_changed_pass_worse_fails():
    new = [row("N1"), row("C1"), row("T1", verdicts=("HIGH_RISK", "CLEAR")), row("C2", people=2, people_ok=True)]
    d = regress.compare(BASE, new)
    assert d["better"] == ["C1"] and d["changed"] == ["T1"] and d["people_better"] == ["C2"]
    assert regress.exit_code([d], False) == 0
    worse = regress.compare(BASE, [row("N1"), row("C1", correct=False, verdicts=("HIGH_RISK",)),
                                   row("T1", correct=False, verdicts=("CLEAR",)), row("C2", people=3, people_ok=False)])
    assert worse["worse"] == ["T1"] and regress.exit_code([worse], False) == 1
    people = regress.compare(BASE, [row("N1", people=2, people_ok=False), *BASE[1:]])
    assert people["people_worse"] == ["N1"] and regress.exit_code([people], False) == 1


def test_missing_or_failed_pairs_make_the_check_incomplete():
    """빠진 짝이 있으면 점수가 같아 보여도 통과가 아니다 (판정이 실패한 짝은 결과에서 빠진다)."""
    d = regress.compare(BASE, BASE[:3])
    assert d["missing"] == ["C2"] and regress.exit_code([d], False) == 2
    assert regress.exit_code([regress.compare(BASE, BASE)], True) == 2
    assert regress.exit_code([regress.compare(BASE, [*BASE, row("N9")])], False) == 2


def test_update_refuses_incomplete_results(tmp_path):
    assert regress.write_baseline(3, "v", BASE, root=tmp_path) is None
    path = regress.baseline_path(3, "v", tmp_path)
    saved = path.read_text(encoding="utf-8")
    assert [r["pair"] for r in json.loads(saved)] == ["N1", "C1", "T1", "C2"]
    # 영상이 없어 대상 목록에서 빠진 짝·빈 결과·실패·건너뜀 — 기존 기준을 그대로 둔다
    assert "없음" in regress.write_baseline(3, "v", BASE[:3], root=tmp_path)
    assert "비었음" in regress.write_baseline(3, "v", [], root=tmp_path)
    assert regress.write_baseline(3, "v", BASE, failed=[{"pair": "C2", "error": "x"}], root=tmp_path)
    assert regress.write_baseline(3, "v", BASE, skipped=["C2"], root=tmp_path)
    assert path.read_text(encoding="utf-8") == saved
    assert regress.write_baseline(3, "v", BASE[:3], allow_remove=True, root=tmp_path) is None
    assert len(json.loads(path.read_text(encoding="utf-8"))) == 3


def test_settings_that_would_be_silently_ignored_are_refused():
    assert regress.check_sets(["risk.exit_hold_seconds=0", "fusion.release_delay_seconds=1"], False, False) is None
    assert "--replay" in regress.check_sets(["identity.late_merge_threshold=0.9"], False, False)
    assert regress.check_sets(["identity.late_merge_threshold=0.9"], True, False) is None
    assert "직접" in regress.check_sets(["tracker.name=bytetrack"], True, False)
    assert "--identity-check" in regress.check_sets(["risk.swap_threshold=0.5"], False, False)
    assert regress.check_sets(["risk.swap_threshold=0.5"], False, True) is None


# ---------------------------------------------------------------- --strict (후속 89 — 규칙이 다른 회차를 안 건드렸는지)
def strict_row(pair, last, people=2, people_ok=True, correct=True, verdicts=None):
    r = row(pair, correct=correct, verdicts=verdicts or tuple(last.values()), people=people, people_ok=people_ok)
    r["last_verdicts"] = dict(last)
    return r


def test_strict_catches_the_alarm_moving_to_another_customer():
    base = [strict_row("T1", {"1": "HIGH_RISK", "2": "CLEAR"})]
    new = [strict_row("T1", {"1": "CLEAR", "2": "HIGH_RISK"}, verdicts=("HIGH_RISK", "CLEAR"))]
    d = regress.compare(base, new)
    assert d["customers"] == ["T1"] and regress.exit_code([d], False) == 0        # 기본 check 는 예전처럼 통과
    d["strict"] = regress.strict_problems(d, 3)
    assert d["strict"] and regress.exit_code([d], False) == 1


def test_strict_does_not_excuse_a_better_pair_whose_people_count_got_worse():
    # 점수는 좋아졌는데(절도를 잡음) 이미 틀린 손님 수가 3 → 4 — 맞음은 경보만 보므로 따로 걸러야 한다
    base = [strict_row("T1", {"1": "CLEAR", "2": "CLEAR"}, people=3, people_ok=False, correct=False)]
    new = [strict_row("T1", {"1": "HIGH_RISK", "2": "CLEAR"}, people=4, people_ok=False)]
    d = regress.compare(base, new)
    assert d["better"] == ["T1"] and d["people_count_bad"] == ["T1"]
    assert regress.strict_problems(d, 4, {"4:T1"})                      # --expect 로 열어도 손님 수는 안 봐준다
    assert regress.exit_code([{**d, "strict": regress.strict_problems(d, 4, {"4:T1"})}], False) == 1


def test_strict_passes_a_fixed_people_count_and_an_expected_verdict_change():
    base = [strict_row("N1", {"1": "HIGH_RISK"}, people=3, people_ok=False, correct=False)]
    new = [strict_row("N1", {"1": "CLEAR"}, people=2, people_ok=True)]
    d = regress.compare(base, new)
    assert d["people_count_bad"] == []
    assert regress.strict_problems(d, 4) == ["N1: 판정이 바뀜 (본 짝이면 --expect 4:N1)"]
    assert regress.strict_problems(d, 4, {"4:N1"}) == []
    assert regress.strict_problems(d, 3, {"4:N1"})                      # 회차가 다르면 안 열림


def owner_row(pair, history, **kw):
    """판정 이력(시간 순서의 손님 · 판정)까지 가진 새 기준의 짝."""
    last = {}
    for pid, level in history:
        last[pid] = level
    r = strict_row(pair, last, verdicts=tuple(level for _, level in history), **kw)
    r["verdict_owners"] = [list(x) for x in history]
    return r


def test_strict_catches_an_earlier_alarm_moving_to_another_customer():
    """마지막 판정은 둘 다 CLEAR 로 같아도 중간에 울린 경보의 주인이 바뀌면 걸린다 (Codex 코드 리뷰 R1)."""
    base = [owner_row("T1", [("1", "HIGH_RISK"), ("1", "CLEAR"), ("2", "CLEAR")])]
    new = [owner_row("T1", [("2", "HIGH_RISK"), ("1", "CLEAR"), ("2", "CLEAR")])]
    assert base[0]["verdicts"] == new[0]["verdicts"] and base[0]["last_verdicts"] == new[0]["last_verdicts"]
    d = regress.compare(base, new)
    assert d["customers"] == ["T1"] and d["verdicts_changed"] == []
    d["strict"] = regress.strict_problems(d, 3)
    assert d["strict"] and regress.exit_code([d], False) == 1
    same = regress.compare(base, [owner_row("T1", [("1", "HIGH_RISK"), ("1", "CLEAR"), ("2", "CLEAR")])])
    assert same["customers"] == [] and regress.strict_problems(same, 3) == []


def test_baseline_keeps_the_verdict_history(tmp_path):
    rows = [owner_row("T1", [("1", "HIGH_RISK"), ("2", "CLEAR")])]
    assert regress.write_baseline(5, "ps", rows, root=tmp_path) is None
    saved = regress.load_baseline(5, "ps", tmp_path)
    assert saved[0]["verdict_owners"] == [["1", "HIGH_RISK"], ["2", "CLEAR"]]
    assert regress.compare(saved, rows)["customers"] == []


def test_strict_skips_customer_check_on_old_baselines():
    old = [row("T1", verdicts=("HIGH_RISK",))]                          # last_verdicts 없는 옛 기준
    d = regress.compare(old, [strict_row("T1", {"1": "HIGH_RISK"}, people=1)])
    assert d["customers"] == [] and d["customers_unchecked"] == ["T1"]
    assert regress.strict_problems(d, 3) == []


def test_sensor_modes_exist_only_for_the_shoot_with_a_sensor_log(monkeypatch, capsys):
    """센서 로그는 4 · 5차에만 해당한다 (3차를 뺌: 사용자 2026-11-27, 후속 84 · 5차를 넣음: 후속 89) — 3차는 영상만 · 결제뿐이고
    센서 기준 파일도 없다. 센서 방식이 쓰는 레인은 그 회차의 믿는 레인(shoots.Shoot.sensor_lanes)과 같다."""
    import pytest

    import dual_eval
    import shoots

    for shoot, modes in regress.MODES.items():
        has_sensor = shoot >= 3 and shoots.get(shoot).sensor
        assert any(spec.get("sensor") for spec in modes.values()) == has_sensor, shoot
        for mode in ("s", "ps"):
            assert regress.baseline_path(shoot, mode).exists() == (mode in modes), (shoot, mode)
            if mode in modes:
                assert modes[mode]["lanes"] == shoots.get(shoot).sensor_lanes, (shoot, mode)
    assert set(regress.MODES[3]) == {"v", "p"}
    assert set(regress.MODES[4]) == set(regress.MODES[5]) == {"v", "s", "p", "ps"}
    # 3차를 센서로 판정해 달라고 하면 돌리지 않고 까닭을 말한다
    monkeypatch.setattr("sys.argv", ["dual_eval.py", "judge", "--shoot", "3", "--sensor"])
    with pytest.raises(SystemExit) as stop:
        dual_eval.main()
    assert stop.value.code == 2 and "4 · 5차에만" in capsys.readouterr().err
    dual_eval.set_profile(2)
