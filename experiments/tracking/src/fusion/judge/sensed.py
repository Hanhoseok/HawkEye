"""DualJudge 의 한 부분 — 센서 기록이 온 순간 그 개수를 손님 장부에 먼저 넣는다 (fusion.sensor_instant).

선반 방문이 끝나 그 센서 기록을 묶어 가면 방문이 대신한다. 그때까지는 센서 줄이 개수를 세고, 주인은 장면마다 다시 본다.

    _count_sensed   새로 온 센서 기록을 줄로 적고, 주인을 정해 장부에 넣는다
    _sensed_owner   센서 기록 한 개의 주인 — 그 종류를 손에 든 사람 → 칸에 손이 닿은 한 명 → 선반 앞 한 명
    _locked · _put_owners · _locked_count   꺼낸 · 놓은 순간에 정해 둔 주인 (방문이 끝날 때 다시 정하지 않는다)
    _settle_sensed  센서 기록을 묶은 방문이 나오면 먼저 센 것을 지운다

이 파일의 상태: _sensed · _sensor_end
다른 부분에서 쓰는 것: held (held.py — 센서 줄도 거기에 적고, 카메라가 센 줄을 읽는다)
"""

from __future__ import annotations

from collections import Counter

from ...core.types import Frame
from ...risk.customers import HeldItem
from ..shelf_events import SensorEvent


class SensorFirst:
    def _reset_sensed(self) -> None:
        """이 부분의 상태를 처음으로."""
        self._sensed: dict[int, list[dict]] = {}
        """센서 기록 번호 → 그 기록으로 먼저 센 줄들 (self.held 안의 cam = "sensor" 줄, 개수만큼). 본 기록은 빈 목록이라도 들어 있다
        (fusion.sensor_instant). 줄: count(+1 꺼냄 · −1 되돌림) · sensor((기록 번호, 몇째)) · lane · how(주인을 정한 근거) ·
        counted(주인을 정해 장부에 넣었나 — 못 정했으면 pid = −1, why = 까닭)."""
        self._sensor_end: dict[int, float] = {}
        """센서 기록 번호 → 그 기록을 묶어 간 선반 방문이 끝난 때 (ms)."""

    def _sensor_counts_kind(self, name: str) -> bool:
        """센서가 그 종류를 지금 세고 있나 — 그 종류의 센서 줄이 아직 방문으로 안 바뀌고 남아 있다."""
        return any(r["until_ms"] is None and r["name"] == name for rows in self._sensed.values() for r in rows)

    def _count_sensed(self, frame: Frame) -> None:
        """센서 기록이 온 순간 그 개수를 손님 장부에 먼저 넣는다 (규칙은 설정 fusion.sensor_instant 의 설명)."""
        book = getattr(self.risk, "book", None)
        kinds = self.config.sensor_kinds
        if book is None or not kinds:
            return
        now = frame.pts_ms
        for i, s in enumerate(self.fuser.sensors):
            if i in self._sensed or s.time_ms > now:
                continue
            rows = self._sensed[i] = []
            kind = kinds.get(s.slot)
            removed, added = self.fuser._sensor_counts([s])
            if kind is None or i in self.fuser._sensor_used or not (removed or added):
                continue   # 판정에 안 쓰는 레인 · 선반 방문이 이미 묶어 간 기록 · 개수 변화가 없는 기록
            for k in range(removed + added):
                row = {"pid": -1, "name": kind, "seen_ms": s.at_ms, "ms": now, "counted": False, "why": "", "until_ms": None,
                       "cam": "sensor", "count": 1 if k < removed else -1, "sensor": (i, k), "lane": s.slot}
                rows.append(row)
                self.held.append(row)
        live = [r for rows in self._sensed.values() for r in rows if r["until_ms"] is None]
        if not live:
            return
        # 센서가 세고 있는 종류는 카메라가 손에서 보고 먼저 센 줄을 지운다 — 센서가 대신 센다. 장면마다 다시 본다: 카메라 줄의 종류는
        # 읽기가 쌓이며 바뀐다 (5차 N11: 든 물건 둘의 종류가 서로 바뀌어 읽혔다). 지운 줄은 '누가 들었나'의 근거로 남는다
        sensed = {r["name"] for r in live}
        for row in self.held:
            if (row.get("item") is not None and row["counted"] and row["until_ms"] is None and row["name"] in sensed
                    and row.get("end") != "놓음" and book.remove_held(row["item"])):
                row["until_ms"], row["by"] = now, "sensor"
        # 주인 — 장면마다 다시 본다: 든 사람이 뒤에 보이면 그 사람에게 옮긴다 (선반 방문이 끝나면 방문이 정한다)
        for row in live:
            if row.get("backed"):
                continue
            s = self.fuser.sensors[row["sensor"][0]]
            early = s.at_ms - self.config.event_tolerance_seconds * 1000.0 - s.lag_ms(self.config.sensor_lag_seconds)
            owner, how, backed, sure = self._sensed_owner(row, s, early, live, book)
            if owner is None:
                if not row["counted"]:
                    row["why"] = f"주인 미정 — {how}"
                continue
            if row["counted"]:
                if owner == book.resolve(row["pid"]):
                    # 먼저 정해 둔 주인의 손에서 그 종류를 봤다 — 두 근거가 같은 사람이다 (근거는 든 것을 본 쪽으로 적는다)
                    row.update(backed=backed, sure=bool(row.get("sure")) or sure, how=how)
                    continue
                # 다른 손님 손에서 그 종류를 봤다 — 그 손님에게 옮긴다. 먼저 정해 둔 줄은 여기서 끝나고 새 줄이 잇는다
                book.drop_sensed({row["sensor"][0]}, row["sensor"][1])
                row["until_ms"], row["end"] = now, "옮김"
                row = {k: v for k, v in row.items() if k != "end"} | {"until_ms": None}
                self._sensed[row["sensor"][0]].append(row)
                self.held.append(row)
            book.add_held(HeldItem(owner, row["name"], self.fuser.overview_axis.to_frame(early), frame.index, s.at_ms,
                                   None, row["count"], row["sensor"]), now)
            row.update(pid=owner, counted=True, why="", how=how, backed=backed, sure=sure, ms=now)

    def _locked(self, sensor: list[SensorEvent]) -> list[tuple[str, int, float]]:
        """그 센서 기록들의 꺼냄 가운데 **꺼낸 순간에 주인을 확실히 정해 둔 것** → [(종류, 손님, 센서 시각 ms), …] (후속 103).
        선반 방문 · 센서만의 방문이 그 기록을 묶어 갈 때 부른다 (ShelfEventFuser.locked) — 그 물건의 주인은 방문 끝에 다시 정하지 않는다."""
        book = getattr(self.risk, "book", None)
        if book is None:
            return []
        out = []
        for s in sensor:
            i = next((i for i, x in enumerate(self.fuser.sensors) if x is s), None)
            for row in self._sensed.get(i, ()):
                if row["until_ms"] is None and row["count"] > 0 and row["counted"] and row["pid"] > 0 and row.get("sure"):
                    out.append((row["name"], book.resolve(row["pid"]), s.at_ms))
        return out

    def _put_owners(self, sensor: list[SensorEvent]) -> list[tuple[str, int, bool]]:
        """그 센서 기록들의 되돌림 가운데 **그 순간 누가 놓았는지 정해 둔 것** → [(종류, 손님, 확실한가), …] (후속 104).
        확실 = 그 순간 칸에 손이 닿은 사람이 한 명. 선반 방문 · 센서만의 방문이 그 기록을 묶어 갈 때 부른다 (ShelfEventFuser.put_by)."""
        book = getattr(self.risk, "book", None)
        if book is None:
            return []
        out = []
        for s in sensor:
            i = next((i for i, x in enumerate(self.fuser.sensors) if x is s), None)
            for row in self._sensed.get(i, ()):
                if row["until_ms"] is None and row["count"] < 0 and row["counted"] and row["pid"] > 0:
                    out.append((row["name"], book.resolve(row["pid"]), bool(row.get("sure"))))
        return out

    def _locked_count(self, pid: int, name: str, until_ms: float, book) -> int:
        """그 손님의 그 종류 가운데 꺼낸 순간에 주인으로 확실히 정해 둔 개수 (until_ms 까지의 센서 기록) — 방문에 넘긴 것 + 아직 방문 전인 것."""
        n = sum(1 for ms, p, k in self.fuser.locked_units if k == name and ms <= until_ms and book.resolve(p) == pid)
        return n + sum(1 for rows in self._sensed.values() for r in rows
                       if r["until_ms"] is None and r["count"] > 0 and r["counted"] and r.get("sure") and r["name"] == name
                       and r["seen_ms"] <= until_ms and r["pid"] > 0 and book.resolve(r["pid"]) == pid)

    def _sensed_owner(self, row: dict, s: SensorEvent, early: float, live: list[dict],
                      book) -> tuple[int | None, str, bool, bool]:
        """센서 기록 한 개의 주인 → (손님, 근거, 든 것으로 받쳐졌나, 확실한가). 못 정하면 (None, 까닭, False, False).

        확실한가 (후속 103) — 꺼냄: 그 종류를 손에 든 것을 본 손님이 **한 명뿐**이었거나 (아직 센서 기록과 안 맞춘 든 줄의
        주인이 한 명), 그 순간 칸에 손이 닿은 사람이 한 명이었다. 그 종류를 든 손님이 여럿이거나 '선반 앞 한 명'으로만 정한 것은 확실하지
        않다. 확실한 것은 방문이 끝날 때 주인을 다시 정하지 않는다 (_locked).
        되돌림 (후속 104): 그 순간 칸에 손이 닿은 사람이 한 명이면 확실. 방문은 놓은 것을 그 순간 정한 손님의 몫에 적는다 (_put_owners).

        꺼냄: 그 종류를 손에 든 것을 카메라가 본 사람 (센서가 지운 카메라 줄의 주인을 물려받는다 — 이 방문에서 센서 몫을 덜 받은 사람부터,
        먼저 든 줄부터). 선반 방문이 끝날 때의 기준과 같다 (그 종류를 먼저 든 사람). 아직 아무도 든 것을 못 봤으면 그 순간 손이 칸에 닿은
        사람이 한 명 → 선반 앞에 한 명 (센서만의 방문과 같은 순서) 으로 먼저 정해 두고, 든 사람이 보이면 그 사람으로 바꾼다.
        되돌림: 손이 닿은 한 명 → 선반 앞 한 명 → 그 종류를 가진 선반 앞 손님이 한 명."""
        if row["count"] > 0:
            given = Counter(book.resolve(r["pid"]) for r in live if r.get("backed") and r["count"] > 0 and r["name"] == row["name"])
            holds = [r for r in self.held
                     if r.get("item") is not None and r["name"] == row["name"] and r["pid"] > 0 and r.get("end") != "놓음"
                     and "sensed" not in r and (r.get("by") == "sensor" or (r["counted"] and r["until_ms"] is None))]
            if holds:
                best = min(holds, key=lambda r: (given[book.resolve(r["pid"])], r["seen_ms"]))
                best["sensed"] = row["sensor"]
                return book.resolve(best["pid"]), "그 종류를 손에 든 사람", True, len({book.resolve(r["pid"]) for r in holds}) == 1
        if row["counted"]:
            return None, "", False, False   # 먼저 정해 둔 주인 그대로 — 든 사람이 보일 때까지
        late = s.at_ms + self.config.event_tolerance_seconds * 1000.0
        touched = {book.resolve(p) for p in self.fuser._touch_owners(early, late, self.fuser.slot_shelf.get(s.slot, s.slot))}
        if len(touched) == 1:
            return touched.pop(), "손-칸 접촉", row["count"] < 0, True
        there = {book.resolve(p) for p in self.fuser.present(early, late)}
        if len(there) == 1:
            return there.pop(), "선반 앞 한 명", row["count"] < 0, False
        if row["count"] > 0:
            return None, f"선반 앞 {len(there)}명 · 그 종류를 든 사람을 아직 못 봄", False, False
        have = [p for p in there if p in book.customers and book.customers[p].picked_kinds().get(row["name"], 0) > 0]
        if len(have) == 1:
            return have[0], "그 종류를 가진 손님이 한 명", True, False
        return None, f"선반 앞 {len(there)}명 · 그 종류를 가진 손님 {len(have)}명", False, False

    def _settle_sensed(self) -> None:
        """센서 기록을 묶은 방문(선반 방문 · 센서만의 방문)이 방금 나왔다 — 그 기록으로 먼저 센 것을 지운다. 방문이 대신한다
        (방문을 장부에 넣기 바로 전에 부른다)."""
        gone = {i for i, rows in self._sensed.items() if i in self.fuser._sensor_used and any(r["until_ms"] is None for r in rows)}
        if not gone:
            return
        book = getattr(self.risk, "book", None)
        if book is not None:
            book.drop_sensed(gone)
        for i in gone:
            s = self.fuser.sensors[i]
            # 센서만의 방문은 기록 시각 + 허용 시간까지를 덮는다 (ShelfEventFuser.sensor_only)
            end = self._sensor_end.get(i, s.at_ms + self.config.event_tolerance_seconds * 1000.0)
            for row in self._sensed[i]:
                if row["until_ms"] is None:
                    row["until_ms"] = max(end, row["ms"])   # 방문이 끝난 뒤에 온 기록 (4차 N04) — 센 순간보다 앞에서 끝나지 않는다
