"""AI 화면 — 그리기와 장면 넘기기 (src/sinks/ai_view.py). 실제 송출(ffmpeg)은 app-pos 의 FrameStreamer 시험이 본다."""

from dataclasses import dataclass
from types import SimpleNamespace

import numpy as np

from src.core.types import RiskLevel
from src.multicam import store_view
from src.sinks.ai_view import AiView, draw


@dataclass
class Obs:
    bbox: tuple
    person_id: int | None = None


class FakeStreamer:
    def __init__(self, fail: bool = False):
        self.pushed, self.fail, self.closed = [], fail, False

    def push(self, camera_id, image):
        if self.fail:
            raise RuntimeError("중계기 꺼짐")
        self.pushed.append((camera_id, image))

    def stats(self):
        return {"cam1": {"sent": len(self.pushed), "dropped": 0, "restarts": 0}}

    def close(self):
        self.closed = True


def frame(w=1920, h=1080):
    return SimpleNamespace(image=np.zeros((h, w, 3), np.uint8))


def step(*people):
    return SimpleNamespace(drawable=list(people))


def test_draw_shrinks_and_keeps_the_original():
    image = np.zeros((1080, 1920, 3), np.uint8)
    out = draw(image, [Obs((400, 200, 800, 1000), 3)])
    assert out.shape == (540, 960, 3) and image.sum() == 0          # 원본에는 안 그린다
    assert out[300, 200].sum() > 0, "상자 왼쪽 변 (400 → 200)"
    assert out[300, 300].sum() == 0, "상자 안은 비어 있다"


def test_draw_colors_the_alerted_customer_and_follows_merged_numbers():
    image = np.zeros((540, 960, 3), np.uint8)
    plain = draw(image, [Obs((100, 100, 300, 500), 7)], levels={})
    red = draw(image, [Obs((100, 100, 300, 500), 7)], levels={2: RiskLevel.HIGH_RISK}, resolve=lambda p: 2 if p == 7 else p)
    b, g, r = (int(v) for v in red[300, 100])
    assert r > 200 and g < 100, "경보 손님은 빨강"
    assert int(plain[300, 100][1]) > 150, "경보 없는 손님은 초록"


def test_draw_marks_products_and_unnumbered_people():
    image = np.zeros((540, 960, 3), np.uint8)
    out = draw(image, [Obs((600, 100, 700, 300), -1), Obs((10, 10, 50, 90), None)],
               products=[["cantata", 200.0, 200.0, 240.0, 280.0, 0.8]])
    assert out[240, 200].sum() > 0 and out[200, 600].sum() > 0


def test_draw_gives_even_size_for_the_encoder():
    out = draw(np.zeros((721, 1283, 3), np.uint8), [])
    assert out.shape[0] % 2 == 0 and out.shape[1] % 2 == 0


def test_view_sends_each_camera_under_its_stream_name():
    s = FakeStreamer()
    view = AiView(s, {"angle1": "cam1", "angle0": "cam2"}, overview="angle1")
    view("angle1", frame(), step(Obs((0, 0, 100, 100), 1)), None, [], None)
    view("angle0", frame(), step(), [["cantata", 1, 1, 9, 9, 0.5]], [], None)
    view("angle9", frame(), step(), None, [], None)                 # 모르는 카메라는 안 보낸다
    assert [cam for cam, _ in s.pushed] == ["cam1", "cam2"]
    assert s.pushed[0][1].shape == (540, 960, 3)


def test_view_remembers_the_last_verdict_only_for_the_overview_camera():
    s = FakeStreamer()
    view = AiView(s, {"angle1": "cam1", "angle0": "cam2"}, overview="angle1")
    person = Obs((400, 200, 800, 1000), 5)
    view("angle1", frame(), step(person), None, [SimpleNamespace(person_id=5, level=RiskLevel.HIGH_RISK)], None)
    view("angle0", frame(), step(person), None, [], None)           # 선반 카메라의 5번은 다른 번호 체계
    view("angle1", frame(), step(person), None, [SimpleNamespace(person_id=5, level=RiskLevel.CLEAR)], None)
    red, other, cleared = (img[300, 200] for _, img in s.pushed)
    assert int(red[2]) > 200 and int(red[1]) < 100
    assert int(other[1]) > 150 and int(cleared[1]) > 150


def test_view_never_raises_into_the_pipeline():
    view = AiView(FakeStreamer(fail=True), {"angle1": "cam1"}, overview="angle1")
    view("angle1", frame(), step(), None, [], None)
    view("angle1", SimpleNamespace(image=None), step(), None, [], None)
    assert view.failed == 1
    assert "실패 1번" in view.close()


def test_close_reports_and_closes():
    s = FakeStreamer()
    view = AiView(s, {"angle1": "cam1"}, overview="angle1")
    view("angle1", frame(), step(), None, [], None)
    assert "cam1 1장" in view.close() and s.closed


def test_alert_color_follows_the_customer_after_a_number_swap():
    """번호 맞바뀜을 되돌린 뒤에는 추적 번호와 손님 번호가 다르다 — 경보 색은 판정의 손님 번호를 따라간다."""
    judge = SimpleNamespace(store_id=lambda screen: {1: 2, 2: 1}.get(screen, screen))   # 화면 1번 = 손님 2
    merged = {7: 1}.get                                                                # 신원 합침: 추적 7번 → 화면 1번
    view_id = store_view(judge, lambda p: merged(p, p))
    assert [view_id(7), view_id(1), view_id(2), view_id(9)] == [2, 2, 1, 9]
    assert store_view(judge, None)(1) == 2

    s = FakeStreamer()
    view = AiView(s, {"angle1": "cam1"}, overview="angle1")
    left, right = Obs((200, 200, 600, 1000), 7), Obs((1200, 200, 1600, 1000), 2)
    view("angle1", frame(), step(left, right), None, [SimpleNamespace(person_id=2, level=RiskLevel.HIGH_RISK)], view_id)
    _, img = s.pushed[0]
    on_left, on_right = img[300, 100], img[300, 600]          # 각 상자의 왼쪽 변 (960 폭으로 줄인 자리)
    assert int(on_left[2]) > 200 and int(on_left[1]) < 100      # 손님 2 (추적 7번) 가 빨강
    assert int(on_right[1]) > 150                               # 손님 1 (추적 2번) 은 그대로
