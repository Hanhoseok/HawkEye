"""DualJudge 의 한 부분 — 그 자리의 상품이 아닌 것이 놓였나 (fusion.lane_kind_check · shelf_kind_check).

**기록만 한다** — 알림을 내거나 손님의 판정을 바꾸지 않는다 (사용자 결정 2026-12-07). 방문의 놓음 종류만 카메라가 본 것으로 고친다.

    _kind_event   진열대 카메라의 선반 물품 종류 검사 (ShelfKindWatch) 가 낸 것을 kind_finds 에 적는다
    _lane_check   방문이 묶은 센서 기록 가운데 놓음을 보고, 레인의 상품이 아닌 것이 놓였으면 방문의 종류를 고친다

이 파일의 상태: kind_finds (kinds 는 DualJudge.__init__ 이 만든다)
"""

from __future__ import annotations

from collections import Counter
from dataclasses import replace

from ...risk.customers import UNKNOWN_KIND, ShelfVisit


class LaneKinds:
    def _reset_lane_kinds(self) -> None:
        """이 부분의 상태를 처음으로."""
        if self.kinds is not None:
            self.kinds.reset()
        self.kind_finds: list[dict] = []
        """그 자리의 상품이 아닌 것이 놓였다고 본 것의 기록 (fusion.lane_kind_check · shelf_kind_check) — **기록만 한다**, 알림을 내거나
        손님의 판정을 바꾸지 않는다 (사용자 결정 2026-12-07, 후속 97 덧붙임). ms(본 때) · lane · kind(그 자리의 상품) ·
        seen(카메라가 본 종류, 못 봤으면 None) · pid(그 방문의 손님, 모르면 -1) · pids(그 사이 선반 앞에 있던 손님들) ·
        what(wrong · restored) · why(근거)."""

    def _kind_event(self, e: dict) -> None:
        """선반 물품 종류 검사가 낸 것 하나 (어긋남 · 바로잡힘) 를 기록(kind_finds)에 적는다. 어긋남이면 그 사이 선반 앞에 있던 손님도
        함께 적는다 — 기록일 뿐 그 손님의 판정은 안 바뀐다."""
        lanes = [lane for lane, k in self.config.sensor_kinds.items() if k == e["expected"]]
        lane = lanes[0] if len(lanes) == 1 else "선반"      # 그 종류의 센서 레인이 하나면 그 이름으로 (레인 구역은 안 쓴다)
        row = {"ms": e["ms"], "confirmed_ms": e["confirmed_ms"], "lane": lane, "kind": e["expected"], "seen": e["seen"],
               "pid": -1, "pids": [], "what": e["what"], "box": list(e["box"]),
               "why": f"선반 카메라가 그 자리의 물건을 {self.config.shelf_kind_hold_seconds:g}초 이어서 그 종류로 읽음"}
        if e["what"] != "wrong":
            self.kind_finds.append(row)
            return
        book = getattr(self.risk, "book", None)
        people: list[int] = []
        if book is not None and e["start_ms"] is not None and e["end_ms"] is not None:
            people = sorted({book.resolve(p) for p in self.fuser.present(e["start_ms"], e["end_ms"])})
        row["pids"], row["pid"] = people, people[0] if len(people) == 1 else -1
        for a in self.kind_finds:
            # 같은 일을 센서 + 장부 근거(_lane_check)가 먼저 적었으면 거기에 보탠다
            if a.get("what", "wrong") == "wrong" and a["kind"] == e["expected"] and a.get("seen") in (None, e["seen"]) \
                    and e["start_ms"] is not None and e["start_ms"] <= a["ms"] <= e["confirmed_ms"]:
                a.update({k: v for k, v in row.items() if k not in ("ms", "pid", "why")}, seen=e["seen"],
                         why=a["why"] + " · " + row["why"])
                return
        self.kind_finds.append(row)

    def _lane_check(self, fused: ShelfVisit, shares: list[ShelfVisit], used: list[int], start_ms: float,
                    end_ms: float) -> ShelfVisit:
        """방금 만든 방문(fused + 사람별로 나눈 나머지 shares)이 묶은 센서 기록(used) 가운데 놓음을 본다 — 그 레인의 상품이 아닌 것이
        놓였으면 그 놓음의 종류를 카메라가 본 것으로 바꾼 방문을 돌려주고 기록(kind_finds)에 적는다 (규칙은 설정 fusion.lane_kind_check 의 설명)."""
        book = getattr(self.risk, "book", None)
        kinds = self.config.sensor_kinds
        if not self.config.lane_kind_check or book is None or not kinds or not used:
            return fused
        put: list[tuple[str, str, float]] = []      # 놓음 하나마다 (레인, 레인의 상품, 기록 시각)
        took: Counter = Counter()                   # 이 방문에서 센서 레인에서 꺼낸 것
        for i in used:
            s = self.fuser.sensors[i]
            kind = kinds.get(s.slot)
            removed, added = self.fuser._sensor_counts([s])
            if kind is None:
                continue
            took[kind] += removed
            put += [(s.slot, kind, s.at_ms)] * added
        if not put:
            return fused
        # ① 장부: 그 방문에 있던 손님들이 가진 것 (센서로 먼저 센 줄은 뺀다 — 이 방문의 꺼냄 · 놓음이 이미 들어 있다)
        people = {book.resolve(p) for p in self.fuser.present(start_ms, end_ms)}
        people |= {book.resolve(v.person_id) for v in [fused, *shares] if v.person_id > 0}
        have: Counter = Counter(took)
        for p in people:
            c = book.customers.get(p)
            if c is not None:
                have.update({k: n for k, n in replace(c, held=[h for h in c.held if h.sensor is None]).picked_kinds().items() if n > 0})
        # ② 선반 물품 종류 검사: 이 방문이 시작된 뒤 그 레인의 상품 자리에 다른 종류가 선 것을 선반 카메라가 확인했다
        stood: dict[str, list[str]] = {}
        if self.kinds is not None:
            for e in self.kinds.events:
                if e["what"] == "wrong" and e["ms"] >= start_ms:
                    stood.setdefault(e["expected"], []).append(e["seen"])
        wrong: list[tuple[str, str, str | None, float, str]] = []
        for lane, kind, ms in put:
            if stood.get(kind):
                wrong.append((lane, kind, stood[kind].pop(0), ms, "선반 카메라가 그 자리에 다른 종류가 선 것을 봄"))
            elif have[kind] > 0 or have[UNKNOWN_KIND] > 0:
                key = kind if have[kind] > 0 else UNKNOWN_KIND
                have[key] -= 1                      # 가진 것을 도로 놓았다
            elif people:
                wrong.append((lane, kind, None, ms, "그 방문의 손님 누구도 그 종류를 가진 적이 없음"))
            # 그 방문에 누가 있었는지 모르면 (선반 앞에서 본 손님이 없다) 장부로는 말할 수 없다 — 걸지 않는다
        if not wrong:
            return fused
        # 놓은 것은 나눈 몫(shares)에 적혀 있을 수도 있다 (후속 104) — 그 종류의 놓음이 적힌 방문을 찾아 거기서 고친다
        parts = [fused, *shares]
        kinds_of = [list(v.added_kinds) for v in parts]
        dropped = [0] * len(parts)
        by_sensor = Counter(kind for _, kind, _ in put)
        texts = []
        for lane, kind, other, ms, why in wrong:
            at = next((k for k, names in enumerate(kinds_of) if kind in names), None)
            added = kinds_of[at] if at is not None else []
            if kind in added and other is not None and added.count(other) > by_sensor[other]:
                # 카메라가 본 그 놓음이 이미 따로 세어져 있다 (센서보다 더 본 것으로) — 센서의 놓음과 같은 물건이다. 한 번만 센다
                added.remove(kind)
                dropped[at] += 1
            elif kind in added:
                added[added.index(kind)] = other or UNKNOWN_KIND
            texts.append(f"{lane} ({kind} 자리) 에 {other or '다른 물품'}")
            if any(a.get("what", "wrong") == "wrong" and a["kind"] == kind and a.get("seen") == other and a["ms"] >= start_ms
                   for a in self.kind_finds if other is not None):
                continue                            # 선반 물품 종류 검사가 이미 적었다 — 방문의 종류만 고친다
            who = parts[at].person_id if at is not None else fused.person_id      # 그 놓음이 적힌 몫의 손님
            self.kind_finds.append({"ms": ms, "lane": lane, "kind": kind, "seen": other, "pid": who, "why": why,
                                    "what": "wrong"})
        for k in range(1, len(parts)):
            if tuple(kinds_of[k]) != tuple(parts[k].added_kinds):
                shares[k - 1] = replace(parts[k], added=parts[k].added - dropped[k], added_kinds=tuple(kinds_of[k]))
        return replace(fused, added=fused.added - dropped[0], added_kinds=tuple(kinds_of[0]),
                       detail=fused.detail + " / 레인의 상품과 다른 물품이 놓임: " + ", ".join(texts))
