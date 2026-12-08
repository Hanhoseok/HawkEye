"""상자(x1, y1, x2, y2)끼리 겹친 정도를 재는 셈. 층마다 따로 적어 두던 것을 한 곳에 모았다."""
from __future__ import annotations


def iou(a, b) -> float:
    """겹친 넓이 ÷ 합친 넓이."""
    x1, y1 = max(a[0], b[0]), max(a[1], b[1])
    x2, y2 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def overlap(a, b) -> float:
    """겹친 넓이 ÷ 작은 상자 넓이 (한 상자가 다른 상자 안에 통째로 들면 1.0)."""
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    small = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return w * h / small if small > 0 else 0.0


def covered(mine, other) -> float:
    """mine 상자 넓이 가운데 other 가 덮은 비율."""
    w = min(mine[2], other[2]) - max(mine[0], other[0])
    h = min(mine[3], other[3]) - max(mine[1], other[1])
    area = (mine[2] - mine[0]) * (mine[3] - mine[1])
    return w * h / area if w > 0 and h > 0 and area > 0 else 0.0
