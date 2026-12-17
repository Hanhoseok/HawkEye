"""DualJudge 의 한 부분 — 매장 카메라가 두 사람의 번호를 뒤바꿔 붙인 것을 진열대 카메라로 알아채 되돌린다.

매장 신원은 매장 카메라의 화면 신원 그대로다. 번호가 뒤바뀐 것을 알아챘을 때만 그때부터 두 번호를 서로 바꿔 읽는다
(fusion.swap_repair) — 짝 · 손님 장부 · 판정에는 바꿔 읽은 번호 (매장 신원) 가 들어간다.

    알아채는 길 ①  두 화면 짝이 서로 맞바뀌었고, 그 무렵 매장 카메라의 두 상자만 겹쳤다        _repair_swaps
    알아채는 길 ②  합쳐졌던 상자가 다시 생긴 순간, 진열대 카메라의 앞뒤 순서로 묻는다          _ask_detail (fusion.swap_ask_detail)
    되돌리기       짝 기록 · 선반 앞 기록 · 손에 든 것의 주인을 바꿔 읽는다                    _read_swapped · _swap_held

이 파일의 상태: _store · swaps · flips · asks · _merges · _boxes · watch · _closed_seen
다른 부분에서 쓰는 것: held (held.py — 든 것의 주인을 옮긴다), RAY_STEP (link_points.py)
"""

from __future__ import annotations

from collections import deque
from dataclasses import replace
from typing import Callable

from ...core.boxes import overlap
from ..confusion import ConfusionWatch


class SwapRepair:
    def _reset_swaps(self) -> None:
        """이 부분의 상태를 처음으로."""
        self._store: dict[int, int] = {}
        """전체 카메라 화면 신원 → 매장 신원. 번호 맞바뀜을 되돌린 신원만 들어 있다 (fusion.swap_repair). 없는 신원은 화면 신원 그대로."""
        self.swaps: list[dict] = []
        """되돌린 번호 맞바뀜: ms(이때부터 바꿔 읽음) · screen(화면 신원 둘) · store(그 둘이 그 전까지 가리키던 매장 신원) · 근거."""
        self._merges: list[dict] = []
        """손님 장부에 넘긴 합침 기록 (매장 신원으로 바꿔 적은 것). 받은 합침 기록과 길이가 같다."""
        self._boxes: dict[str, deque] = {"detail": deque(), "overview": deque()}
        """최근 장면의 사람 상자 (ms, {신원: 상자}) — 번호 맞바뀜 확인에 쓴다."""
        self._closed_seen = 0
        self.watch = {view: ConfusionWatch(limit=self.config.swap_overlap) for view in ("detail", "overview")}
        """카메라마다 두 사람을 헷갈린 구간 (겹침 · 합쳐짐). 번호 맞바뀜을 되돌릴 때 '언제부터'를 여기서 묻는다 (fusion.swap_since_confusion)."""
        self.flips: list[dict] = []
        """두 화면 짝이 서로 뒤집혔지만 전체 카메라 번호 맞바뀜으로 안 본 것 — 까닭과 함께 (재 보려고 적어 둔다)."""
        self.asks: list[dict] = []
        """전체 카메라에서 합쳐졌던 상자가 다시 생긴 순간마다 선반 카메라에 물은 것 (fusion.swap_ask_detail): ms · store(사라졌던 번호,
        남아 있던 번호) · say("바뀜" · "그대로" · "못 물음") · why · gap_cm(사라졌던 번호의 사람이 앞이면 +) · samples."""

    def store_id(self, screen_id: int) -> int:
        """전체 카메라 화면 신원(합친 뒤 번호) → 매장 신원."""
        return self._store.get(screen_id, screen_id)

    def screen_id(self, store_id: int) -> int:
        """매장 신원 → 지금 그 사람에게 붙어 있는 전체 카메라 화면 신원."""
        for screen, store in self._store.items():
            if store == store_id:
                return screen
        return store_id

    def final_id(self, person_id: int, resolve: Callable[[int], int] | None = None) -> int:
        """판정에 적힌 번호 → 끝까지 합친 뒤의 매장 신원. resolve = 전체 카메라의 마지막 합침 풀이.
        번호를 바꿔 읽은 적이 있으면 화면 신원의 합침 풀이를 그대로 쓸 수 없어 손님 장부의 합침 기록을 따른다."""
        if self.swaps:
            return self.risk.book.resolve(person_id)
        return resolve(person_id) if resolve else person_id

    def _renamed(self, item, resolve):
        """화면 신원으로 적힌 관찰·집기 후보를 매장 신원으로. 바꿔 읽는 신원이 아니면 그대로 돌려준다."""
        if item.person_id <= 0:
            return item
        store = self._store.get(resolve(item.person_id) if resolve else item.person_id)
        return item if store is None else replace(item, person_id=store)

    def _note_merges(self, merges: list[dict]) -> list[dict]:
        for m in merges[len(self._merges):]:
            if m["from"] in self._store or m["into"] in self._store:
                gone = m["from"]
                m = {**m, "from": self.store_id(m["from"]), "into": self.store_id(m["into"])}
                self._store.pop(gone, None)   # 합쳐져 없어진 화면 신원
            self._merges.append(m)
        return self._merges

    def _note_boxes(self, view: str, pts_ms: float, boxes: dict) -> None:
        self.watch[view].update(pts_ms, boxes)
        if not self.config.swap_repair:
            return
        seen = self._boxes[view]
        seen.append((pts_ms, boxes))
        horizon = pts_ms - self.config.window_seconds * 1000.0 * 4.0
        while seen and seen[0][0] < horizon:
            seen.popleft()

    @staticmethod
    def box_overlap(a, b) -> float:
        """두 상자가 겹친 넓이 ÷ 작은 상자 넓이."""
        return overlap(a, b)

    def _most_overlap(self, view: str, x: int, y: int, start: float, end: float) -> float | None:
        """그 시간 동안 두 사람이 한 장면에 함께 나온 것 중 가장 많이 겹친 정도. 함께 나온 장면이 없으면 None."""
        found = [self.box_overlap(boxes[x], boxes[y]) for ms, boxes in self._boxes[view]
                 if start <= ms <= end and x in boxes and y in boxes]
        return max(found) if found else None

    def _repair_swaps(self, now_ms: float) -> None:
        """방금 닫힌 조각에서 선반 카메라 두 사람의 짝이 서로 맞바뀌었고, 그 무렵 전체 카메라의 두 상자는 겹쳤는데
        선반 카메라의 두 상자는 떨어져 있었으면 — 전체 카메라가 번호를 뒤바꿔 붙인 것이다. 이번 조각 시작부터 두 번호를 바꿔 읽는다."""
        limit = self.config.swap_overlap
        for d1, d2, a, b in self.linker.mutual_swaps():
            (start, _, _), (since, end, _) = list(self.linker.windows)[-2:]
            over = self._most_overlap("overview", a, b, start, end)
            shelf = self._most_overlap("detail", d1, d2, start, end)
            if over is None or shelf is None or over < limit or shelf >= limit:
                why = ("함께 나온 장면 없음" if over is None or shelf is None
                       else "두 카메라 모두 겹침" if over >= limit else "전체 카메라가 안 겹침")
                self.flips.append({"ms": since, "found_ms": now_ms, "store": [a, b], "detail": [d1, d2], "why": why,
                                   "overview_overlap": None if over is None else round(over, 3),
                                   "detail_overlap": None if shelf is None else round(shelf, 3)})
                continue
            seen_since = since
            """전체 카메라가 본 것(자리 · 선반 앞에 있던 사람 · 팔 뻗기 · 든 상품)을 바꿔 읽기 시작할 때."""
            episode = self.watch["overview"].find(a, b, start, end) if self.config.swap_since_confusion else None
            if episode is not None and episode.switch_ms is not None:
                seen_since = min(since, episode.switch_ms)
            screens, moved = self._read_swapped(a, b, since, seen_since, now_ms)
            self.swaps.append({"ms": since, "found_ms": now_ms, "screen": screens, "store": [a, b],
                               "detail": [d1, d2], "overview_overlap": round(over, 3), "detail_overlap": round(shelf, 3),
                               "seen_ms": seen_since, "held_moved": moved, "how": "pair",
                               "episode": None if episode is None else episode.to_dict()})

    def _read_swapped(self, a: int, b: int, since_ms: float, seen_ms: float, now_ms: float) -> tuple[list[int], int]:
        """매장 신원 a · b 를 서로 바꿔 읽기 시작한다 — 짝 기록은 since_ms 부터, 전체 카메라가 본 것은 seen_ms 부터.
        (그 두 사람의 화면 신원, 주인을 옮긴 '든 것' 수)를 돌려준다."""
        screen_a, screen_b = self.screen_id(a), self.screen_id(b)
        self.linker.swap_overview(a, b, since_ms, seen_ms)
        self.fuser.swap_overview(a, b, seen_ms)
        moved = self._swap_held(a, b, seen_ms, now_ms) if seen_ms < since_ms else 0
        self.watch["overview"].rename(a, b)
        for screen, store in ((screen_a, b), (screen_b, a)):
            if screen == store:
                self._store.pop(screen, None)
            else:
                self._store[screen] = store
        return [screen_a, screen_b], moved

    def _toward_camera(self, point: tuple[float, float]) -> tuple[float, float] | None:
        """그 바닥 점에서 전체 카메라 쪽을 가리키는 방향 (단위 벡터) — 화면에서 아래쪽이 카메라에 가깝다."""
        if not self.floor.image_side_ok(*point):
            return None
        x, y = self.floor.to_image(*point)
        if not self.floor.on_floor_side(x, y + self.RAY_STEP):
            return None
        below = self.floor.to_floor(x, y + self.RAY_STEP)
        dx, dy = below[0] - point[0], below[1] - point[1]
        norm = (dx * dx + dy * dy) ** 0.5
        return (dx / norm, dy / norm) if norm > 1e-9 else None

    def _depth_order(self, hidden: int, kept: int, episode, now_ms: float) -> dict:
        """사라졌던 번호(hidden)와 남아 있던 번호(kept)의 사람 가운데 누가 전체 카메라 쪽에 가까웠나 — 선반 카메라의 발 자리로.
        say: "바뀜"(사라졌던 번호의 사람이 앞 — 남은 상자는 앞사람을 따라가므로 번호가 바뀐 것) · "그대로" · "못 물음"."""
        window = self.config.window_seconds * 1000.0
        ask = {"ms": now_ms, "gone_ms": episode.gone_ms, "store": [hidden, kept], "say": "못 물음", "why": "",
               "detail": None, "gap_cm": None, "samples": 0}
        if self.detail_floor is None:
            return {**ask, "why": "선반 카메라 바닥 지도 없음"}
        start = episode.start_ms
        before = {d: self.linker.owner(d, start - 2.0 * window, start) for d in self.linker.detail_ids(start - window)}
        mine = [d for d, o in before.items() if o == hidden]
        other = [d for d, o in before.items() if o == kept]
        if len(mine) != 1 or len(other) != 1:
            return {**ask, "why": "헷갈리기 전에 선반 카메라 짝이 한 사람씩이 아님"}
        d1, d2 = mine[0], other[0]
        ask["detail"] = [d1, d2]
        since = episode.gone_ms - window
        if self.watch["detail"].find(d1, d2, since, now_ms, 0.0) is not None:   # 발 자리를 재는 바로 그 시간에
            return {**ask, "why": "선반 카메라도 두 사람을 헷갈림"}
        feet1, feet2 = self.linker.detail_feet(d1, since, now_ms), self.linker.detail_feet(d2, since, now_ms)
        gaps = []
        for ms in sorted(set(feet1) & set(feet2)):
            p, q = feet1[ms], feet2[ms]
            toward = self._toward_camera(((p[0] + q[0]) / 2.0, (p[1] + q[1]) / 2.0))
            if toward is not None:
                gaps.append((p[0] - q[0]) * toward[0] + (p[1] - q[1]) * toward[1])
        ask["samples"] = len(gaps)
        if len(gaps) < self.config.swap_ask_min_samples:
            return {**ask, "why": "두 사람의 발목이 함께 보인 선반 카메라 장면이 모자람"}
        ask["gap_cm"] = round(sum(gaps) / len(gaps), 1)
        if min(gaps) < 0.0 < max(gaps):
            return {**ask, "why": "앞뒤 순서가 장면마다 다름"}
        if abs(ask["gap_cm"]) < self.config.swap_ask_min_gap_cm:
            return {**ask, "why": "앞뒤 차이가 작음"}
        return {**ask, "say": "바뀜" if ask["gap_cm"] > 0 else "그대로"}

    def _ask_detail(self, now_ms: float) -> dict[int, int]:
        """방금 장면에서 상자가 다시 생긴 사람마다 선반 카메라에 묻고, '바뀜'이면 지금부터 두 번호를 바꿔 읽는다.
        바꿔 읽기 시작한 두 번호 {a: b, b: a} 를 돌려준다 (없으면 빈 사전) — 이 장면에서 이미 모은 것을 부른 쪽이 고쳐 쓴다.
        한 장면에 하나만 바꾼다 (세 사람이 한꺼번에 얽힌 장면은 본 적이 없다)."""
        for hidden, kept, episode in list(self.watch["overview"].returned):
            ask = self._depth_order(hidden, kept, episode, now_ms)
            self.asks.append(ask)
            if ask["say"] != "바뀜":
                continue
            screens, moved = self._read_swapped(hidden, kept, now_ms, episode.gone_ms, now_ms)
            self.swaps.append({"ms": now_ms, "found_ms": now_ms, "screen": screens, "store": [hidden, kept],
                               "detail": ask["detail"], "overview_overlap": None, "detail_overlap": None,
                               "seen_ms": episode.gone_ms, "held_moved": moved, "how": "ask",
                               "gap_cm": ask["gap_cm"], "samples": ask["samples"], "episode": episode.to_dict()})
            return {hidden: kept, kept: hidden}
        return {}

    def _swap_held(self, a: int, b: int, since_ms: float, now_ms: float) -> int:
        """since_ms 부터 전체 카메라가 본 '손에 든 상품'의 주인을 a · b 사이에서 서로 바꾼다: 든 사람 기록, 이미 센 것(손님 장부), 적어 둔 줄."""
        if self.holders is None:
            return 0
        self.holders.swap(a, b, since_ms)
        if self.items is not None:
            self.items.swap(a, b, since_ms)
        flip = {a: b, b: a}
        moved = 0
        for row in self.held:
            if row["seen_ms"] >= since_ms and row["pid"] in flip:
                row["pid"] = flip[row["pid"]]
                self.holders.mark_told(row["pid"], row["name"])   # 옮겨 받은 사람에게 같은 종류를 또 세지 않게
                moved += 1
        seen: set[tuple[int, str]] = set()
        for row in sorted(self.held, key=lambda r: r["seen_ms"]):
            key = (row["pid"], row["name"])
            if row.get("item") is not None or row.get("cam") == "sensor":
                continue   # 물건 단위로 센 것 · 센서가 센 것은 하나마다 따로다 — 같은 종류 둘도 그대로 둔다
            if row["counted"] and row["until_ms"] is None and key in seen:
                row["counted"], row["why"] = False, "번호를 바꿔 읽어 옮겨 옴 — 이미 센 종류"
            elif row["counted"] and row["until_ms"] is None:
                seen.add(key)
        book = getattr(self.risk, "book", None)
        if book is not None and hasattr(book, "swap_held"):
            book.swap_held(a, b, since_ms, now_ms)
        return moved
