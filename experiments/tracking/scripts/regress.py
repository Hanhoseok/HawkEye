"""회귀 검사 — 모든 촬영·모든 판정 방식을 한 번에 돌려 기준(baselines/)과 달라진 짝을 뽑는다.

    python scripts/regress.py check                       # 2·3·4·5차 전부, 기준과 비교
    python scripts/regress.py check --set risk.exit_hold_seconds=0        # 판정 단계 설정을 바꿔 보기
    python scripts/regress.py check --replay --set identity.late_merge_threshold=0.875   # 신원·손 뻗기 설정은 저장분으로 다시 계산
    python scripts/regress.py update                      # 지금 결과를 기준으로
    python scripts/regress.py check --strict --shoot 2 3 4                 # 손님별 판정 · 손님 수까지 하나도 안 바뀌었는지
    python scripts/regress.py check --strict --expect 4:N04               # 사람이 본 짝만 판정이 바뀌어도 통과

- 기준: baselines/shoot<N>_<방식>.json — 짝별 판정·맞음·손님 수 (작은 파일, 커밋함).
  방식: 4 · 5차 v(영상만)·s(센서 — 4차 L1,L2 · 5차 L1~L3)·p(결제 로그)·ps(센서+결제), 3차 v·p(결제 — 사람이 찍은 라벨), 2차 v·p.
  센서 방식은 4 · 5차에만 있다 — 3차는 센서 로그를 판정에 안 쓴다 (사용자 2026-11-27, 후속 84. 3차의 s · ps 기준은 지웠다).
  5차 센서는 세 레인 모두 쓴다 (정상 · 복합 31편 모두 결제 로그와 같다: labels/store01_shoot5/log_balance.csv). 4차 L3 는 못 믿어 뺀다.
- 정답표에 줄이 없고 이름 첫 글자로도 종류를 모르는 짝은 판정 요약처럼 기준에서 뺀다 (dual_eval.summarize 의 unscored).
  5차 L1 · S1 은 2026-12-08 에 정답표(labels/store01_shoot5/truth.csv)에 적어 채점한다 — 그 전에 만든 기준에는 두 짝이 없다.
- 실행 기록: 기본 실행 폴더(4차 outputs/dual_eval_shoot4, 3차 outputs/dual_eval_shoot3_prod — 상품 모델 기록 (후속 56), 2차 outputs/dual_eval_pose3,
  5차 outputs/dual_eval_shoot5). --replay 는 그 폴더의 저장분(cache)으로
  outputs/regress_tmp_shoot<N> 에 관찰 층을 다시 계산한 뒤 거기서 판정한다 (docs/replay-cache.md).
- 종료 코드: 0 = 기준과 같거나 좋아짐, 1 = 나빠진 짝 있음(맞던 짝이 틀림·손님 수가 틀려짐), 2 = 검사가 불완전(빠진 짝·실패한 짝).
- --strict (규칙이 다른 회차를 안 건드렸는지 볼 때): 판정 점수가 좋아진 짝도 그냥 넘기지 않는다 — 맞음(correct)은 영상에 경보가
  있었는지만 보고 손님 수 · 경보 대상과 따로다. 손님 수(관측 인원)는 정답 인원으로 고쳐졌을 때만, 판정 목록 · 손님별 판정 이력
  (verdict_owners — 중간에 울렸다 CLEAR 로 바뀐 경보의 주인까지. 옛 기준은 손님별 마지막 판정)은
  --expect <회차>:<짝> 으로 사람이 본 짝만 바뀌어도 된다. 나머지 변화는 종료 코드 1. 기본 check 는 예전처럼 '판정만 바뀜'을 통과시킨다.
- update 는 결과가 불완전하면(실패·건너뜀·빈 결과·기준에 있던 짝이 빠짐) 기준을 쓰지 않는다. 일부러 짝을 뺄 때만 --allow-remove.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

BASELINES = ROOT / "baselines"
MODES = {
    5: {"v": {}, "s": {"sensor": True, "lanes": ("L1", "L2", "L3")}, "p": {"payments": True},
        "ps": {"sensor": True, "lanes": ("L1", "L2", "L3"), "payments": True}},
    4: {"v": {}, "s": {"sensor": True, "lanes": ("L1", "L2")}, "p": {"payments": True},
        "ps": {"sensor": True, "lanes": ("L1", "L2"), "payments": True}},
    3: {"v": {}, "p": {"payments": True}},
    2: {"v": {}, "p": {"payments": True}},
}
MODE_NAMES = {"v": "영상만", "s": "센서", "p": "결제 기록", "ps": "센서+결제"}


def mode_name(shoot: int, mode: str) -> str:
    """'센서 L1·L2' 처럼 쓰는 레인을 붙인 이름."""
    lanes = MODES[shoot][mode].get("lanes")
    return f"{MODE_NAMES[mode]} {'·'.join(lanes)}" if mode == "s" and lanes else MODE_NAMES[mode]
JUDGE_SECTIONS = {"risk", "fusion"}
"""판정 단계만 다시 돌려도 반영되는 설정 절."""
REPLAY_SECTIONS = {"identity", "interaction", "detail_interaction", "zones"}
"""관찰 층 설정 — 저장분으로 다시 계산(--replay)해야 반영된다."""
KEEP = ("pair", "verdicts", "correct", "people", "people_ok", "no_verdict", "last_verdicts", "verdict_owners")


def customers_changed(base: dict, new: dict) -> bool | None:
    """손님별 판정이 바뀌었나. 기준에 이력(verdict_owners)이 있으면 이력끼리 — 중간에 울렸다 CLEAR 로 바뀐 경보의
    주인까지 — 옛 기준이면 손님별 마지막 판정끼리. 기준에 둘 다 없으면 None (못 견줌)."""
    if base.get("verdict_owners") is not None:
        return [tuple(x) for x in base["verdict_owners"]] != [tuple(x) for x in new.get("verdict_owners") or []]
    if base.get("last_verdicts") is not None:
        return base["last_verdicts"] != new.get("last_verdicts")
    return None


def slim(row: dict) -> dict:
    return {k: row.get(k) for k in KEEP}


def scored(row: dict) -> bool:
    """판정 요약이 채점하는 짝인가 — 정답표에도 없고 이름으로도 종류를 모르는 짝은 아니다 (dual_eval.summarize 와 같은 조건)."""
    return not (row.get("kind") == "기타" and row.get("expected_source") == "name")


def check_sets(sets: list[str], replay: bool, identity_check: bool) -> str | None:
    """--set 이 이 실행 방식으로 반영되는지. 문제가 있으면 안내 문장, 없으면 None."""
    for item in sets:
        key = item.split("=", 1)[0]
        section = key.split(".", 1)[0]
        if section in REPLAY_SECTIONS and not replay:
            return f"{key}: 관찰 층 설정은 판정만 다시 해서는 반영되지 않습니다 — --replay 를 붙이세요"
        if section not in JUDGE_SECTIONS | REPLAY_SECTIONS:
            return (f"{key}: 탐지기·추적기·선반 설정은 저장분으로 시험할 수 없습니다 — "
                    "dual_eval.py run 으로 직접 돌린 뒤 그 폴더를 --out 으로 판정하세요")
        if key.startswith("risk.swap_") and not identity_check:
            return f"{key}: 신원 뒤바뀜 확인은 --identity-check 를 켜야 판정에 들어갑니다"
    return None


def compare(base: list[dict], rows: list[dict]) -> dict:
    """기준과 이번 결과의 차이. 짝 집합이 다르면 missing/extra 에."""
    b = {r["pair"]: r for r in base}
    n = {r["pair"]: r for r in rows}
    both = [p for p in b if p in n]
    return {
        "score": (sum(bool(r["correct"]) for r in b.values()), sum(bool(r["correct"]) for r in n.values())),
        "people": (sum(r["people_ok"] is True for r in b.values()), sum(r["people_ok"] is True for r in n.values())),
        "better": [p for p in both if n[p]["correct"] and not b[p]["correct"]],
        "worse": [p for p in both if b[p]["correct"] and not n[p]["correct"]],
        "people_worse": [p for p in both if b[p]["people_ok"] is True and n[p]["people_ok"] is False],
        "people_better": [p for p in both if b[p]["people_ok"] is False and n[p]["people_ok"] is True],
        "changed": [p for p in both if b[p]["verdicts"] != n[p]["verdicts"] and b[p]["correct"] == n[p]["correct"]],
        "missing": [p for p in b if p not in n],
        "extra": [p for p in n if p not in b],
        # 아래는 --strict 가 쓴다 (맞음과 따로 본 변화)
        "verdicts_changed": [p for p in both if b[p]["verdicts"] != n[p]["verdicts"]],
        "customers": [p for p in both if customers_changed(b[p], n[p])],
        "customers_unchecked": [p for p in both if customers_changed(b[p], n[p]) is None],
        "people_count": [p for p in both if b[p].get("people") != n[p].get("people")],
        "people_count_bad": [p for p in both if b[p].get("people") != n[p].get("people")
                             and not (b[p]["people_ok"] is False and n[p]["people_ok"] is True)],
    }


def strict_problems(d: dict, shoot: int, expect: set[str] = frozenset()) -> list[str]:
    """--strict 에서 걸리는 것. 손님 수는 정답 인원으로 고쳐졌을 때만, 판정 · 손님별 판정은 --expect 로 연 짝만 바뀌어도 된다."""
    problems = [f"{p}: 손님 수가 바뀜 (정답 인원으로 고쳐진 것이 아님)" for p in d["people_count_bad"]]
    for p in sorted(set(d["verdicts_changed"]) | set(d["customers"])):
        if f"{shoot}:{p}" not in expect:
            problems.append(f"{p}: 판정이 바뀜 (본 짝이면 --expect {shoot}:{p})")
    return problems


def exit_code(diffs: list[dict], incomplete: bool) -> int:
    if incomplete or any(d["missing"] or d["extra"] for d in diffs):
        return 2
    if any(d["worse"] or d["people_worse"] or d.get("strict") for d in diffs):
        return 1
    return 0


def baseline_path(shoot: int, mode: str, root: Path = BASELINES) -> Path:
    return root / f"shoot{shoot}_{mode}.json"


def load_baseline(shoot: int, mode: str, root: Path = BASELINES) -> list[dict] | None:
    path = baseline_path(shoot, mode, root)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def write_baseline(shoot: int, mode: str, rows: list[dict], *, failed=(), skipped=(), allow_remove: bool = False,
                   root: Path = BASELINES) -> str | None:
    """기준을 쓴다. 불완전하면 쓰지 않고 이유를 돌려준다 (쓰면 None)."""
    if failed or skipped:
        return f"실패 {[f['pair'] if isinstance(f, dict) else f for f in failed]} · 건너뜀 {list(skipped)} — 기준을 쓰지 않음"
    if not rows:
        return "결과가 비었음 — 기준을 쓰지 않음"
    old = load_baseline(shoot, mode, root)
    if old is not None and not allow_remove:
        gone = sorted({r["pair"] for r in old} - {r["pair"] for r in rows})
        if gone:
            return f"기준에 있던 짝이 이번 결과에 없음 {gone} — 기준을 쓰지 않음 (일부러 뺀 것이면 --allow-remove)"
    path = baseline_path(shoot, mode, root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps([slim(r) for r in rows], ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return None


def run_mode(shoot: int, mode: str, out: Path | None, sets: list[str], identity_check: bool) -> dict:
    """그 촬영·방식으로 판정. {rows, failed, skipped}."""
    import dual_eval

    spec = MODES[shoot][mode]
    dual_eval.set_profile(shoot)
    if out is not None:
        dual_eval.RUN.out = out
    dual_eval.RUN.overrides = list(sets)
    dual_eval.RUN.sensor_lanes = spec.get("lanes")
    dual_eval.RUN.identity_check = identity_check
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            dual_eval.judge(None, True, spec.get("sensor", False), f"regress_{mode}", spec.get("payments", False))
        last = dual_eval.LAST_JUDGE
        return {"rows": [slim(r) for r in last["rows"] if scored(r)], "failed": list(last["failed"]), "skipped": list(last["skipped"])}
    finally:
        dual_eval.RUN.overrides, dual_eval.RUN.sensor_lanes, dual_eval.RUN.identity_check = [], None, False


def replay(shoot: int, sets: list[str]) -> tuple[Path, list[dict]]:
    """기본 실행 폴더의 저장분으로 관찰 층을 다시 계산. (쓴 폴더, 실패 목록)."""
    import dual_eval

    dual_eval.set_profile(shoot)
    source = dual_eval.RUN.out
    out = ROOT / "outputs" / f"regress_tmp_shoot{shoot}"
    dual_eval.RUN.out = out
    dual_eval.RUN.overrides = list(sets)
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            dual_eval.run(None, replay_from=source)
        return out, list(dual_eval.LAST_RUN["failed"])
    finally:
        dual_eval.RUN.overrides = []


def describe(shoot: int, mode: str, d: dict) -> str:
    line = (f"{shoot}차 {mode_name(shoot, mode):8s} 점수 {d['score'][0]} → {d['score'][1]}   "
            f"손님 수 {d['people'][0]} → {d['people'][1]}")
    for key, label in (("better", "좋아짐"), ("worse", "나빠짐"), ("people_better", "손님 수 고쳐짐"),
                       ("people_worse", "손님 수 틀려짐"), ("changed", "판정만 바뀜"), ("customers", "손님별 판정 바뀜"),
                       ("people_count", "손님 수(관측) 바뀜"), ("missing", "빠진 짝"), ("extra", "새 짝")):
        if d.get(key):
            line += f"\n    {label}: {', '.join(d[key])}"
    if "strict" in d and d.get("customers_unchecked"):
        line += f"\n    손님별 판정을 못 견줌 (옛 기준 — update 로 다시 쓰면 견줌): {len(d['customers_unchecked'])}짝"
    for problem in d.get("strict", []):
        line += f"\n    엄격 검사 걸림 — {problem}"
    return line


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("action", choices=["check", "update"])
    ap.add_argument("--shoot", type=int, nargs="+", choices=sorted(MODES), default=sorted(MODES))
    ap.add_argument("--set", action="append", default=[], metavar="절.키=값")
    ap.add_argument("--replay", action="store_true", help="저장분으로 관찰 층을 다시 계산한 뒤 판정 (신원·손 뻗기 설정 시험)")
    ap.add_argument("--identity-check", action="store_true", help="판정에 신원 뒤바뀜 확인을 넣는다 (기본 끔)")
    ap.add_argument("--allow-remove", action="store_true", help="update: 기준에 있던 짝이 빠져도 쓴다")
    ap.add_argument("--strict", action="store_true", help="check: 손님별 판정 · 손님 수까지 견준다 (좋아진 짝도 그냥 안 넘김)")
    ap.add_argument("--expect", action="append", default=[], metavar="회차:짝",
                    help="--strict 에서 판정이 바뀌어도 되는 짝 (사람이 기록을 본 짝만, 예: 4:N04)")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    problem = check_sets(args.set, args.replay, args.identity_check)
    if problem:
        print(problem)
        return 2
    if args.action == "update" and (args.set or args.replay or args.identity_check):
        print("update 는 기본 설정·기본 실행 폴더의 결과만 기준으로 씁니다 (--set·--replay·--identity-check 없이)")
        return 2
    diffs, incomplete = [], False
    for shoot in args.shoot:
        out = None
        if args.replay:
            out, failed = replay(shoot, args.set)
            if failed:
                incomplete = True
                print(f"{shoot}차 다시 계산 실패: " + "; ".join(f"{f['pair']} ({f['error']})" for f in failed[:5]))
        for mode in MODES[shoot]:
            result = run_mode(shoot, mode, out, args.set, args.identity_check)
            if result["failed"] or result["skipped"]:
                incomplete = True
                print(f"{shoot}차 {mode_name(shoot, mode)}: 실패 {[f['pair'] for f in result['failed']]} · 기록 없음 {result['skipped']}")
            if args.action == "update":
                why = write_baseline(shoot, mode, result["rows"], failed=result["failed"], skipped=result["skipped"],
                                     allow_remove=args.allow_remove)
                print(f"{shoot}차 {mode_name(shoot, mode)}: " + (why or f"기준 씀 ({sum(r['correct'] for r in result['rows'])}/{len(result['rows'])})"))
                incomplete = incomplete or bool(why)
                continue
            base = load_baseline(shoot, mode)
            if base is None:
                incomplete = True
                print(f"{shoot}차 {mode_name(shoot, mode)}: 기준 파일 없음 — 먼저 update")
                continue
            d = compare(base, result["rows"])
            if args.strict:
                d["strict"] = strict_problems(d, shoot, set(args.expect))
            diffs.append(d)
            print(describe(shoot, mode, d))
    code = exit_code(diffs, incomplete)
    if args.action == "check":
        print({0: "결과: 기준과 같거나 좋아짐", 1: "결과: 나빠진 짝 있음", 2: "결과: 검사가 불완전 (빠진 짝·실패)"}[code])
    return code


if __name__ == "__main__":
    raise SystemExit(main())
