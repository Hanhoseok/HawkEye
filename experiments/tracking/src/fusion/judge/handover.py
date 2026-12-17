"""DualJudge 의 한 부분 — 손님끼리 건넨 것을 찾아 손님 장부의 건넴 기록을 맞춘다 (fusion.handover).

건넴 = 진열대 카메라가 '손에서 손으로 넘어가는 순간' 을 봤을 때 (사용자 결정 2026-12-08). 매장 카메라만 본 것은 건넴이 아니다.
넘기는 순간을 못 봤어도, 집은 것이 없는 손님이 든 것을 봤고 그것이 적혀 있던 손님이 한 명으로 정해지면 물건은 든 손님의 것으로 센다.

    _passes       카메라마다 본 넘김 (PassWatch) 을 손님으로 이어, 인정할 것을 고른다
    _hand_overs   넘김 · 든 구간을 시간순으로 처음부터 다시 따져 장부의 건넴 기록을 맞춘다 (RiskEngine 이 판정 직전에 부른다)
    _note_touch   두 손님의 상자가 닿은 장면을 적는다 — '직접 집음' 의 후보를 거를 때만 쓴다

이 파일의 상태: hand_checks · pass_checks · _touch · _hand_key (passes 는 DualJudge.__init__ 이 만든다)
다른 부분에서 쓰는 것: _pending_visits · _open_visits (release.py), _locked_count (sensed.py)
"""

from __future__ import annotations

from collections import Counter

from ...core.types import Frame
from ...risk.customers import UNKNOWN_KIND
from ..overview_count import HOLD_WITHIN_MS


class Handovers:
    def _reset_handover(self) -> None:
        """이 부분의 상태를 처음으로."""
        self.hand_checks: list[dict] = []
        """자기 것이 아닌 상품을 든 순간마다 따져 본 것 (fusion.handover, 장면마다 새로 쓴다): ms · pid(든 손님) · name ·
        say("직접 집음" · "넘기는 순간을 못 봄" · "기다림" · "줄 사람 없음" · "못 가름" — 건넴은 pass_checks 에 적힌다) · giver · giver_frames(건넨 손님 손에서 그 종류를 본 장면 수) · why."""
        self._touch: dict[tuple[int, int], list[float]] = {}
        """두 손님의 상자가 닿은 장면의 시각들 (전체 카메라, 작은 번호 먼저). 건넴에는 안 쓴다 (후속 98 — 상자가 닿은 것만으로
        건넴이라 하지 않는다). '직접 집음'(집은 사람 바로잡기)의 후보를 거를 때만 쓴다."""
        for w in self.passes.values():
            w.reset()
        self.pass_checks: list[dict] = []
        """카메라가 본 넘기는 순간마다 (장면마다 새로 쓴다): cam · start_ms · end_ms · giver · receiver (손님 — 선반 카메라의 사람을
        손님에게 못 이었으면 None) · name · frames (함께 닿은 장면 수) · agreed (다른 카메라도 같은 넘김을 봤나) · say
        (건넴 · 기다림 · 건넨 손님이 가진 것이 없음 · 손님을 못 이음 · 매장 카메라만 봄)."""
        self._hand_key = None

    TOUCH_PAD = 0.15
    """두 사람의 상자가 '닿았다' — 상자를 폭의 이만큼씩 넓혀 겹치면. 맞춰 정한 값이 아니다. 건넴에는 안 쓴다 (후속 98) —
    '직접 집음'(집은 사람 바로잡기)의 후보를 거를 때만 쓴다."""

    def _note_touch(self, pts_ms: float, boxes: dict) -> None:
        ids = sorted(boxes)
        for i, a in enumerate(ids):
            ax = (boxes[a][2] - boxes[a][0]) * self.TOUCH_PAD
            for b in ids[i + 1:]:
                bx = (boxes[b][2] - boxes[b][0]) * self.TOUCH_PAD
                if (min(boxes[a][2] + ax, boxes[b][2] + bx) > max(boxes[a][0] - ax, boxes[b][0] - bx)
                        and min(boxes[a][3], boxes[b][3]) > max(boxes[a][1], boxes[b][1])):
                    self._touch.setdefault((a, b), []).append(pts_ms)

    def _touched(self, a: int, b: int, start_ms: float, end_ms: float) -> bool:
        return any(start_ms <= t <= end_ms for t in self._touch.get((min(a, b), max(a, b)), ()))

    def _passes(self, book) -> tuple[list[dict], list[dict]]:
        """건넴으로 인정할 넘김 (선반 카메라가 본 것) 과, 카메라마다 본 넘김 전부 (보여 주려고).

        카메라 하나가 본 넘김 = 한 물건에서 '한 사람만 닿음 → 두 사람이 함께 닿음 → 다른 사람만 닿음' (PassWatch).
        인정 = **선반 카메라가 넘김을 봤다** (사용자 결정 2026-12-08, 후속 100 — "전체 카메라 각도보다 선반 카메라에서 건넴이 더 잘
        보인다"). 그 두 사람이 어느 손님인지 알아야 한다 (두 화면 짝 — 못 이으면 인정하지 않는다).
        매장 카메라도 판단은 하지만 인정에는 안 쓴다: 같은 두 손님 · 같은 방향의 넘김을 event_tolerance_seconds 안에 봤으면 선반
        카메라의 넘김과 같은 것으로 묶어 보여 주고 (agreed), 매장 카메라만 본 것은 건넴이 아니다.
        (후속 98 · 99 에서는 두 카메라가 모두 봐야 인정했다 — 3 · 4 · 5차 자리에서는 매장 카메라가 가려 한 번도 인정되지 않았다.)"""
        tol = self.config.event_tolerance_seconds * 1000.0
        seen: dict[str, list[dict]] = {}
        for cam, watch in self.passes.items():
            for e in watch.events:
                if cam == "detail":
                    who = [self.linker.owner(p, e["start_ms"], e["end_ms"]) for p in (e["giver"], e["receiver"])]
                else:
                    who = [e["giver"], e["receiver"]]
                giver, receiver = [book.resolve(p) if p is not None else None for p in who]
                seen.setdefault(cam, []).append({"cam": cam, "start_ms": e["start_ms"], "end_ms": e["end_ms"], "giver": giver,
                                                 "receiver": receiver, "name": e["name"], "reads": e["reads"],
                                                 "frames": e["frames"], "agreed": False,
                                                 "say": "매장 카메라만 봄" if cam == "overview" else "선반 카메라가 봄"})
        accepted = []
        for d in seen.get("detail", []):
            if d["giver"] is None or d["receiver"] is None or d["giver"] == d["receiver"]:
                d["say"] = "손님을 못 이음"   # 선반 카메라의 그 두 사람이 어느 손님인지 모른다
                continue
            rows, reads = [d], Counter(d["reads"])
            for a in seen.get("overview", []):
                if (not a["agreed"] and (a["giver"], a["receiver"]) == (d["giver"], d["receiver"])
                        and max(a["start_ms"], d["start_ms"]) - min(a["end_ms"], d["end_ms"]) <= tol):
                    a["agreed"] = d["agreed"] = True
                    a["say"] = d["say"]
                    rows.append(a)
                    reads += Counter(a["reads"])
                    break
            accepted.append({"ms": d["start_ms"], "giver": d["giver"], "receiver": d["receiver"], "reads": reads, "rows": rows})
        rows = sorted((r for rs in seen.values() for r in rs), key=lambda r: r["start_ms"])
        return sorted(accepted, key=lambda p: p["ms"]), rows

    def _hand_overs(self, frame: Frame) -> None:
        """손님끼리 건넨 것을 찾아 손님 장부의 건넴 기록을 맞춘다 (fusion.handover — 규칙은 설정의 설명).

        건넴 = 선반 카메라가 본 '손에서 손으로 넘어가는 순간' (_passes, 후속 98 · 100). 그때 건넨 손님이 가진 물건 하나가 받은 손님에게 간다.
        넘기는 순간을 선반 카메라가 못 봤으면 건넴이 아니다. 그래도 **물건은 든 손님의 것으로 센다** (Handover.direct —
        결제 · 확인 필요는 따라가지 않는다): 집은 것이 없는 손님이 든 것을 봤고 그것이 적혀 있던 손님이 한 명으로 정해지면 옮긴다.
        적혀 있던 손님 손에서 본 적이 없으면 '직접 집음', 본 적이 있으면 (전에 '건넴'이라 하던 것 — 건넸을 수도 있다)
        '든 것을 보고 옮김' (Handover.unseen) 이라 적는다.

        처음부터 다시 따진다: 넘김 · 든 구간을 시간순으로 본다. 장부에 이미 있는 건넴은 그대로 두고(건넬 때의 결제 상태를 지킨다),
        새로 생긴 것은 넣고, 없어진 것은 지운다."""
        book = self.risk.book
        key = (len(self.holders.samples), book.changes, len(self._pending_visits), len(self._open_visits),
               sum(len(w.events) for w in self.passes.values()), self.linker.closed)
        if key == self._hand_key:
            return
        axis = self.fuser.overview_axis
        slack = self.config.event_tolerance_seconds * 1000.0
        near = self.config.handover_near_seconds * 1000.0
        waiting = [s for s, _ in self._open_visits] + [s for _, _, s, _ in self._pending_visits]
        wanted: list[tuple[float, int, int, str, bool]] = []   # (ms, 건넨 손님, 받은 손님, 종류, 직접 집음)
        unseen: set[tuple] = set()   # 그 가운데 적혀 있던 손님 손에서도 본 것 — 건넸을 수 있지만 넘기는 순간을 못 봤다
        checks = []

        def have(pid: int, at: int) -> dict[str, int]:
            customer = book.customers.get(pid)
            out = dict(customer.picked_kinds(at)) if customer is not None else {}
            for _, giver, receiver, name, _ in wanted:
                if giver == pid:
                    k = name if out.get(name, 0) > 0 else UNKNOWN_KIND
                    out[k] = out.get(k, 0) - 1
                if receiver == pid:
                    out[name] = out.get(name, 0) + 1
            return {k: n for k, n in out.items() if n > 0}

        accepted, self.pass_checks = self._passes(book)
        steps = [(p["ms"], 0, p) for p in accepted] + [(start, 1, (start, end, pid, name)) for start, end, pid, name in self.holders.holds()]
        for ms, kind, what in sorted(steps, key=lambda x: x[:2]):
            if kind == 0:   # 선반 카메라가 본 넘김
                theirs = have(what["giver"], axis.to_frame(ms))
                read = [n for n, _ in what["reads"].most_common()]
                name = next((n for n in read if theirs.get(n)), None)
                if name is None and theirs.get(UNKNOWN_KIND):
                    name = read[0]
                if name is None and len(theirs) == 1:
                    name = next(iter(theirs))   # 가진 것이 한 종류뿐이다 — 넘긴 것은 그것이다 (종류가 다르게 읽혔다)
                for r in what["rows"]:
                    if any(s <= ms + slack for s in waiting):
                        r["say"] = "기다림"   # 이 순간을 덮을 수 있는 선반 방문이 아직 안 끝났다 — 건넨 손님의 집음이 아직 장부에 없을 수 있다
                    elif name is None:
                        r["say"] = "건넨 손님이 가진 것이 없음"
                    else:
                        r["say"] = "건넴"
                if name is not None and not any(s <= ms + slack for s in waiting):
                    wanted.append((ms, what["giver"], what["receiver"], name, False))
                continue
            start, end, pid, name = what
            pid = book.resolve(pid)
            at = axis.to_frame(start)
            mine = have(pid, at)
            if mine.get(name) or mine.get(UNKNOWN_KIND) or (mine and self.config.handover_own_any):
                continue   # 자기 것을 들었다
            row = {"ms": round(start, 1), "pid": pid, "name": name, "giver": None, "why": ""}
            checks.append(row)
            if any(s <= start + slack for s in waiting):
                row["say"] = "기다림"   # 이 순간을 덮을 수 있는 선반 방문이 아직 안 끝났다 — 직접 집었을 수 있다
                continue
            cands, why = [], []
            for q, other in book.customers.items():
                if q == pid:
                    continue
                theirs = have(q, at)
                if not (theirs.get(name) or theirs.get(UNKNOWN_KIND)):
                    continue
                if not theirs.get(UNKNOWN_KIND) and theirs.get(name, 0) <= self._locked_count(q, name, start + slack, book):
                    # 그 손님의 그 종류는 모두 꺼낸 순간에 그 손님 것으로 확실히 정한 물건이다 — 든 것을 봤다고 옮기지 않는다
                    # (후속 103). 선반 카메라가 넘기는 순간을 본 건넴은 위에서 그대로 옮긴다
                    why.append(f"손님 {q} 의 {name} 은 꺼낸 순간에 그 손님 것으로 정함")
                    continue
                if not (other.first_seen_ms <= start <= other.last_seen_ms + 1000.0):
                    why.append(f"손님 {q} 는 그때 매장에 없었음")
                elif not self._touched(pid, q, start - near, start + near):
                    why.append(f"손님 {q} 와 닿지 않았음")
                elif self.holders.count(q, name, start, min(end, start + HOLD_WITHIN_MS)) >= self.holders.min_frames:
                    why.append(f"손님 {q} 도 그때 들고 있었음")
                else:
                    cands.append(q)
            if len(cands) > 1:   # 그 종류를 가장 늦게까지 들고 있던 손님
                seen = {q: self.holders.last_seen(q, name, start) for q in cands}
                best = sorted((t, q) for q, t in seen.items() if t is not None)
                cands = [best[-1][1]] if best and (len(best) == 1 or best[-1][0] > best[-2][0]) else cands
            if len(cands) == 1 and any(p["giver"] == cands[0] and p["receiver"] == pid and start < p["ms"] <= start + near for p in accepted):
                # 매장 카메라가 받은 손님 손에서 먼저 봤고, 곧이어 선반 카메라가 그 두 손님의 넘김을 봤다 — 같은 일이다.
                # 여기서 옮기면 넘김 때 건넨 손님에게 물건이 없어 건넴이 안 된다 (3차 N09: 든 것 7.9초, 넘김 8.8초)
                row["giver"], row["say"] = cands[0], "넘기는 순간을 봄"
            elif len(cands) == 1:
                # 물건은 든 손님의 것으로 센다 (건넴이 아니다 — 결제 · 확인 필요는 따라가지 않는다).
                # 적혀 있던 손님 손에서 그 종류를 본 적이 없으면 든 손님이 직접 집었고 주인을 잘못 정했던 것이다 (4차 C12).
                # 본 적이 있으면 건넸을 수도 있지만, 넘기는 순간을 선반 카메라가 본 것이 아니라 건넴으로 안 친다 (후속 98 · 100)
                seen = self.holders.count(cands[0], name, 0.0, start - 0.1)
                row["giver"], row["giver_frames"] = cands[0], seen
                row["say"] = "직접 집음" if seen < self.config.handover_giver_frames else "넘기는 순간을 못 봄"
                wanted.append((start, cands[0], pid, name, True))
                if seen >= self.config.handover_giver_frames:
                    unseen.add(wanted[-1])
            else:
                row["say"] = "못 가름" if cands else "줄 사람 없음"
                row["why"] = (f"줄 수 있던 손님이 {len(cands)}명" if cands else "; ".join(why))
        self.hand_checks = checks

        old = {(h.ms, h.giver, h.receiver, h.name, h.direct): h for h in book.handovers}
        for k, h in old.items():
            if k not in wanted:
                book.drop_handover(h)
        for k in wanted:
            if k not in old:
                ms, giver, receiver, name, direct = k
                book.hand_over(giver, receiver, name, ms, axis.to_frame(ms), frame.pts_ms, direct)
        for h in book.handovers:
            h.unseen = (h.ms, h.giver, h.receiver, h.name, h.direct) in unseen
        self._hand_key = (len(self.holders.samples), book.changes, len(self._pending_visits), len(self._open_visits),
                          sum(len(w.events) for w in self.passes.values()), self.linker.closed)
