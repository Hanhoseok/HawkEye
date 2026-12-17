"""DualJudge 의 한 부분 — 카메라가 손에 든 것을 본 순간 그 손님의 물건으로 먼저 센다 (fusion.overview_instant · item_tracks).

선반 방문은 선반을 가린 사람이 비켜야 끝난다. 그때까지 개수를 기다리지 않고 손에 든 것을 먼저 세고, 방문이 끝나 넘어오면
그 방문의 개수 · 주인이 먼저 센 것을 대신한다.

    _count_held     매장 카메라가 '손에 들었다' 고 확정한 것을 센다 (물건 단위로 따라가는 중이면 _count_items 로)
    _count_items    물건 단위로: 선반에서 나와 손에 들린 물건 +1, 도로 놓은 물건 −1. 두 카메라가 본 같은 물건은 한 줄
    _bind_item · _join_items · _seen_together   두 카메라가 본 것이 같은 물건인가
    _rename_item    한 줄의 종류 = 그 물건을 본 카메라들이 읽은 것을 합쳐 가장 많은 것
    _settle_held    방금 넘긴 선반 방문이 덮는 '든 것' 을 지운다

이 파일의 상태: held (든 것을 본 기록 — sensed.py 도 센서 줄을 여기에 적는다) · _item_rows · _item_wait · _covered · _settled · _put_back
다른 부분에서 쓰는 것: _sensor_counts_kind (sensed.py), visit_delay_ms (release.py)
"""

from __future__ import annotations

from collections import Counter
from dataclasses import replace

from ...core.types import Frame
from ...risk.customers import HeldItem
from ..item_tracks import SAME_MOMENT_MS, ItemEvent, ItemTracker

SENSOR_COUNTS = "센서가 세는 종류 — 센서 기록을 따름"
"""카메라가 손에서 본 물건을 안 센 까닭: 그 종류는 센서가 이 방문에서 이미 세고 있다 (fusion.sensor_instant)."""


class HeldItems:
    def _reset_held(self) -> None:
        """이 부분의 상태를 처음으로."""
        self.held: list[dict] = []
        """손에 든 것을 본 기록 (fusion.overview_instant): pid · name · seen_ms(처음 본 때) · ms(확정한 때) · counted(셌나) ·
        why(안 셌으면 까닭) · until_ms(이것을 대신한 선반 방문이 끝난 때 — 아직 안 바뀌었으면 None).
        물건 단위로 센 줄(fusion.item_tracks)에는 item(장부의 물건 번호) · cam(본 카메라: overview · detail · both) ·
        holding(지금 그 물건을 든 것으로 보는 카메라들) · left(놓았다고 봤지만 장부에는 남은 카메라 → 그때 ms) ·
        end("놓음" = 선반에 도로 놓아 끝남)가 더 있다."""
        self._item_rows: dict[tuple[str, int], dict] = {}
        """(카메라, 그 카메라의 물건 번호) → 장부의 든 것 한 줄. 두 카메라가 본 같은 물건은 같은 줄을 가리킨다."""
        self._item_wait: list[ItemEvent] = []
        """선반 카메라가 본 물건의 일 가운데 아직 손님에게 못 이은 것 (두 화면 짝이 생기기를 기다린다)."""
        self._covered: list[tuple[float, float, float]] = []
        """이미 넘긴 선반 방문이 덮는 시간 (시작, 끝, 방문이 끝난 때) — 그 사이에 처음 본 든 것이 뒤늦게 오면 세지 않는다."""
        self._settled: list[tuple[float, float]] = []
        """방금 넘긴 선반 방문 (시작 · 끝 ms). 넘기는 쪽 (_release) 이 적고 _settle_held 가 꺼내 쓴다."""
        self._put_back: list[tuple[float, float]] = []
        """방금 넘긴 방문 가운데 돌려놓음을 확인한 것 (시작 · 끝 ms) — 그 시간에 카메라가 본 '놓음'은 진짜다."""

    def _count_held(self, frame: Frame) -> None:
        """전체 카메라가 방금 '손에 들었다'고 확정한 상품을 그 손님의 물건으로 먼저 센다 (fusion.overview_instant).

        선반 방문은 선반을 가린 사람이 비켜야 끝난다 — 그때까지 개수를 기다리지 않는다. 손에서 처음 보기 조금 전에 선반 앞에 있던
        사람만 센다 (들고 들어온 손님 · 계산대에서 건네받은 일행은 안 센다)."""
        book = getattr(self.risk, "book", None)
        if book is None:
            return
        near = self.config.overview_instant_near_seconds * 1000.0
        axis = self.fuser.overview_axis
        if self.items is not None:
            self._count_items(frame, book, axis.to_frame, near)
            return
        for pid, name, seen_ms, ms in self.holders.fresh():
            at_shelf = pid in {book.resolve(p) for p in self.fuser.present(seen_ms - near, ms)}
            self.held.append({"pid": pid, "name": name, "seen_ms": seen_ms, "ms": ms, "counted": at_shelf,
                              "why": "" if at_shelf else "선반 앞에 있지 않았음", "until_ms": None})
            if at_shelf:
                book.add_held(HeldItem(pid, name, axis.to_frame(seen_ms - near), frame.index, seen_ms), frame.pts_ms)
            elif self.config.hold_per_run:
                self.holders.drop(pid, name)   # 선반에서 시작한 든 구간이 아니다 — 버린다. 끊겼다 다시 들면 또 따진다

    def _count_items(self, frame: Frame, book, to_frame, near: float) -> None:
        """물건 단위로 센다 (fusion.item_tracks): 선반에서 나와 손에 들린 물건은 +1, 선반에 도로 놓은 물건은 −1.
        선반 밖에서 처음 나타난 상자는 '안 셈'으로만 적는다. 종류가 바뀌어 읽히면 종류만 고친다 (개수는 그대로)."""
        events = [("overview", e) for e in self.items.fresh()]
        if self.items_detail is not None:
            # 선반 카메라가 본 것은 그 화면의 사람을 손님에게 이은 뒤에 넣는다. 짝이 아직 없으면 방문을 넘길 때까지만 기다린다
            wait, self._item_wait = self._item_wait, []
            held_back: set[int | None] = set()
            for e in wait:
                row = self._item_rows.get(("detail", e.item))
                if e.kind in ("kind", "back"):
                    # 그 물건의 집음이 아직 기다리는 중이면 같이 기다린다. 집음이 버려졌으면 (줄이 없으면) 같이 버려진다
                    if e.item in held_back:
                        self._item_wait.append(e)
                    elif row is not None:
                        events.append(("detail", replace(e, pid=row["pid"])))
                    continue
                owner = self.linker.owner(e.pid, e.seen_ms, e.ms)
                if owner is not None:
                    events.append(("detail", replace(e, pid=book.resolve(owner))))
                elif frame.pts_ms - e.ms <= self.visit_delay_ms:
                    self._item_wait.append(e)
                    held_back.add(e.item)
                elif e.kind == "pick":
                    self.held.append({"pid": -1, "name": e.name, "seen_ms": e.seen_ms, "ms": e.ms, "counted": False,
                                      "why": "선반 카메라의 사람을 손님에게 못 이음", "until_ms": None, "cam": "detail"})
        for cam, e in sorted(events, key=lambda ce: ce[1].ms):
            row = self._item_rows.get((cam, e.item))
            if e.kind == "pick":
                row = self._bind_item(cam, e, book)
                if row is not None:
                    continue   # 다른 카메라가 이미 센 그 물건이다 — 개수는 그대로, 종류만 합쳐 다시 본다
                row = {"pid": e.pid, "name": e.name, "seen_ms": e.seen_ms, "ms": e.ms, "counted": True, "why": "",
                       "until_ms": None, "item": sum(1 for r in self.held if r.get("item") is not None), "cam": cam,
                       "holding": [cam]}
                self.held.append(row)
                self._item_rows[(cam, e.item)] = row
                done = next((end for start, until, end in self._covered if start <= e.seen_ms <= until), None)
                if done is not None:
                    row["until_ms"] = done   # 그 시간을 덮는 방문을 이미 넘겼다 — 방문의 개수가 이 물건을 이미 세었다
                elif self._sensor_counts_kind(e.name):
                    # 센서가 이 방문에서 그 종류를 이미 세고 있다 — 카메라가 본 것은 더하지 않는다 (누가 들었는지는 이 줄에 남는다)
                    row["counted"], row["why"], row["by"] = False, SENSOR_COUNTS, "sensor"
                else:
                    book.add_held(HeldItem(e.pid, e.name, to_frame(e.seen_ms - near), frame.index, e.seen_ms, row["item"]),
                                  frame.pts_ms)
            elif e.kind == "reject":
                if any(r.get("item") is not None and r["until_ms"] is None and r["counted"] and cam not in r["holding"]
                       and book.resolve(r["pid"]) == e.pid for r in self.held):
                    continue   # 다른 카메라가 이미 센 그 손님의 물건이 이 카메라에 보인 것이다 — '안 셈'으로 적지 않는다
                self.held.append({"pid": e.pid, "name": e.name, "seen_ms": e.seen_ms, "ms": e.ms, "counted": False,
                                  "why": e.why, "until_ms": None, "cam": cam})
            elif row is None or row.get("end") == "놓음":
                continue
            elif e.kind == "back":
                # 이 카메라는 도로 놓는 것을 봤다. 장부가 그 물건을 아직 갖고 있으면 (다른 카메라가 들고 있다고 보거나,
                # 선반 방문의 개수로 이미 바뀌었으면) 개수는 그대로 두고 '이 카메라는 놓았다고 봤다'만 적는다 —
                # 든 채 선반 앞에 머문 것을 한 카메라가 '놓음'으로 볼 수 있다 (4차 N08-1, 3차 T08 선반 카메라).
                # 그 카메라가 그 손님의 물건을 다시 보면 새 물건이 아니라 이 물건이다 (_bind_item).
                # 방문의 개수로 바뀐 물건을 정말 놓았으면 그 놓음은 방문 (센서 · 선반 지도) 이 센다
                row["holding"] = [c for c in row["holding"] if c != cam]
                if row["until_ms"] is None and not row["holding"]:
                    if book.remove_held(row["item"]):
                        row["until_ms"], row["end"] = e.ms, "놓음"
                else:
                    row.setdefault("left", {})[cam] = e.ms
            elif row["until_ms"] is not None:
                continue   # 이미 선반 방문의 개수로 바뀐 물건이다
            elif e.kind == "kind":
                self._rename_item(row, book)
        if self.items_detail is not None:
            self._join_items(frame.pts_ms, book)
        for row in self.held:
            if row.get("cam") == "both" and row["until_ms"] is None:
                self._rename_item(row, book)   # 두 카메라가 읽은 것을 합치면 어느 한쪽의 종류가 안 바뀌어도 많은 쪽이 바뀔 수 있다

    def _seen_together(self, row: dict, cam: str, n: int) -> tuple[int, int] | None:
        """장부의 이 줄(다른 카메라가 센 물건)과 cam 카메라의 물건 n 이 같은 물건인가 (후속 86).

        두 카메라가 그 물건을 **같은 시각에 실제로 본** 장면이 '든 것으로 보는 장면 수'(min_frames) 이상이고, 그 장면들에서 읽힌 손
        (왼 · 오른 손목)이 다른 쪽이 더 많지 않으면 같은 물건이다. 맞으면 (손이 같은 장면 − 다른 장면, 함께 본 장면), 아니면 None.

        전에는 '같은 손님의 든 것 가운데 이 카메라가 아직 안 든 가장 이른 줄' = 본 순서로 묶었다. 한 카메라의 헛것 하나가 그 자리를
        차지하면 다른 카메라의 진짜 물건이 거기에 묶였다 (4차 N03: 선반 카메라가 6.29초에 센 마우스 줄에 전체 카메라의 10.07초
        칸타타가 묶임 — 두 카메라가 함께 본 적이 없는 것끼리). 손을 모르는 장면(손목이 안 보임 · 두 손목이 다 가까움)은
        같다 · 다르다 어느 쪽 근거도 아니다 — 손을 하나도 못 읽었으면 시각만으로 묶는다."""
        mine = self._tracker(cam).items[n].sights
        together = same = diff = 0
        for (other, m), r in self._item_rows.items():
            if r is not row or other == cam:
                continue
            theirs = self._tracker(other).items[m].sights
            k = 0
            for ms, side in mine:
                while k < len(theirs) and theirs[k][0] < ms - SAME_MOMENT_MS:
                    k += 1
                near = [(abs(t - ms), s) for t, s in theirs[k:k + 8] if abs(t - ms) <= SAME_MOMENT_MS]
                if not near:
                    continue
                together += 1
                seen = min(near, key=lambda x: x[0])[1]
                if side is not None and seen is not None:
                    same += side == seen
                    diff += side != seen
        if together < self.items.min_frames or diff > same:
            return None
        return same - diff, together

    def _tracker(self, cam: str) -> ItemTracker:
        return self.items if cam == "overview" else self.items_detail

    def _join_items(self, now_ms: float, book) -> None:
        """따로 센 두 줄이 같은 물건으로 드러나면 하나로 합친다 — 한 카메라씩만 든 것으로 보는 같은 손님의 두 줄을 두 카메라가
        함께 보게 됐다 (_seen_together). 집을 때는 한 카메라만 봤고 다른 카메라는 뒤에 따로 본 물건이다 (개수 −1, 이른 줄이 남는다)."""
        while True:
            alone = [r for r in self.held if r.get("item") is not None and r["counted"] and r["until_ms"] is None
                     and len(r["holding"]) == 1 and not r.get("left")]
            best = None
            for a in alone:
                for (cam, n), b in self._item_rows.items():
                    if b is a or b not in alone or cam in a["holding"] or b["holding"] != [cam] \
                            or book.resolve(a["pid"]) != book.resolve(b["pid"]) or self._tracker(cam).items[n].returned_ms is not None:
                        continue
                    score = self._seen_together(a, cam, n)
                    if score is not None and (best is None or score > best[0]):
                        best = (score, a, b)
            if best is None:
                return
            keep, gone = sorted(best[1:], key=lambda r: r["seen_ms"])
            for key, r in self._item_rows.items():
                if r is gone:
                    self._item_rows[key] = keep
            keep["holding"] += gone["holding"]
            keep["cam"] = "both"
            book.remove_held(gone["item"])
            gone.update(counted=False, why=f"다른 카메라가 센 물건과 같은 물건 — {now_ms / 1000:.2f}초에 함께 봄", until_ms=now_ms, holding=[])
            self._rename_item(keep, book)

    def _bind_item(self, cam: str, e: ItemEvent, book) -> dict | None:
        """이 카메라가 방금 본 물건이 장부에 이미 있는 물건인가 — ① 이 카메라가 놓았다고 봤지만 장부에 남은 물건,
        ② 그 손님의 든 것 가운데 이 카메라는 안 들고 있고 **다른 카메라가 같은 시각에 함께 본** 줄 (_seen_together).
        여럿이면 손이 같게 읽힌 장면이 가장 많은 줄. 함께 본 적이 없으면 같은 물건인지 모른다 — 새 물건으로 센다
        (뒤에 함께 보이면 _join_items 가 합친다)."""
        rows = sorted((r for r in self.held if r.get("item") is not None and r["counted"] and r.get("end") != "놓음"
                       and book.resolve(r["pid"]) == e.pid), key=lambda r: r["seen_ms"])
        # 이 카메라가 '놓았다'고 봤지만 장부에는 남아 있는 물건이 먼저다 — 놓은 것이 아니라 잠깐 선반에 겹쳐 보인 것이다.
        # 선반 방문의 개수로 이미 바뀐 물건도 여기 든다 (놓음은 안 빼고 다시 집음만 더하면 1개가 늘어난다 — 3차 T08 · 4차 N08-2)
        for row in rows:
            if cam in row.get("left", {}):
                del row["left"][cam]
                row["holding"].append(cam)
                self._item_rows[(cam, e.item)] = row
                return row
        seen = [(score, -row["seen_ms"], k) for k, row in enumerate(rows) if row["until_ms"] is None and cam not in row["holding"]
                for score in [self._seen_together(row, cam, e.item)] if score is not None]
        if seen:
            row = rows[max(seen)[2]]
            self._item_rows[(cam, e.item)] = row
            row["holding"].append(cam)
            row["cam"] = "both"
            self._rename_item(row, book)
            return row
        return None

    def _rename_item(self, row: dict, book) -> None:
        """장부 한 줄의 종류 = 그 물건을 본 카메라들이 읽은 것을 합쳐 가장 많은 것."""
        reads: Counter = Counter()
        for (cam, n), r in self._item_rows.items():
            if r is row:
                reads.update((self.items if cam == "overview" else self.items_detail).items[n].reads)
        if not reads:
            return
        best, n = reads.most_common(1)[0]
        if best != row["name"] and n > reads[row["name"]] and book.rename_held(row["item"], best):
            row["name"] = best

    def _settle_held(self) -> None:
        """방금 넘긴 선반 방문이 덮는 '든 것'을 지운다 — 그 방문의 개수 · 주인이 대신한다 (방문을 장부에 넣기 바로 전에 부른다)."""
        settled, self._settled = self._settled, []
        slack = self.config.event_tolerance_seconds * 1000.0   # 방문의 시작(선반 카메라가 본 가림)과 전체 카메라 시각의 어긋남 (3차 C02: 0.3초 앞)
        self._covered += [(start_ms - slack, end_ms + self.visit_delay_ms, end_ms) for start_ms, end_ms in settled]
        put_back, self._put_back = self._put_back, []
        for start_ms, end_ms in put_back:
            # 방문이 돌려놓음을 확인했다 (센서 · 선반 지도가 뺀다) — 그 시간에 카메라가 본 '놓음'은 진짜이니 다시 보면 새 물건이다
            for row in self.held:
                for cam, ms in list(row.get("left", {}).items()):
                    if start_ms - slack <= ms <= end_ms + self.visit_delay_ms:
                        del row["left"][cam]
        book = getattr(self.risk, "book", None)
        if book is None or not self.held:
            return
        for start_ms, end_ms in settled:
            gone = book.drop_held(start_ms - slack, end_ms + self.visit_delay_ms)
            for h in gone:
                for row in self.held:
                    if (row["until_ms"] is None and row["counted"] and row.get("cam") != "sensor"
                            and row["seen_ms"] == h.seen_ms and row["name"] == h.name):
                        row["until_ms"] = end_ms
            for row in self.held:
                # 센서가 대신 세게 된 카메라 줄 — 센서 기록이 방문이 끝난 뒤에 왔으면 그 줄은 방문 끝까지만이다 (그 뒤는 방문의 개수)
                if (row.get("by") == "sensor" and row["until_ms"] is not None and row["until_ms"] > end_ms
                        and start_ms - slack <= row["seen_ms"] <= end_ms + self.visit_delay_ms):
                    row["until_ms"] = end_ms
