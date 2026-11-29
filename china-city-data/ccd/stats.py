# -*- coding: utf-8 -*-
"""极小统计工具。只为不引入 numpy / scipy —— 这个项目一共用到两个函数。"""
from __future__ import annotations


def ranks(v):
    """秩（升序）。并列取平均秩，与 R / scipy 的 'average' 一致。"""
    order = sorted(range(len(v)), key=lambda i: v[i])
    r = [0.0] * len(v)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and v[order[j + 1]] == v[order[i]]:
            j += 1
        avg = (i + j) / 2 + 1
        for k in range(i, j + 1):
            r[order[k]] = avg
        i = j + 1
    return r


def spearman(xs, ys):
    """Spearman 秩相关。样本 < 3 或某一侧无方差时返回 0。"""
    n = len(xs)
    if n < 3 or n != len(ys):
        return 0.0
    rx, ry = ranks(xs), ranks(ys)
    mx, my = sum(rx) / n, sum(ry) / n
    cov = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    vx = sum((a - mx) ** 2 for a in rx) ** 0.5
    vy = sum((b - my) ** 2 for b in ry) ** 0.5
    return cov / (vx * vy) if vx and vy else 0.0


# 能级序号：一线=1 … 五线=6。城市越小序号越大，而城市越小通常越便宜，
# 所以"指标跟随能级"在原始 Spearman 里是**负**相关。取反后 1 = 完全跟随。
TIER_RANK = {"一线": 1, "新一线": 2, "二线": 3, "三线": 4, "四线": 5, "五线": 6}


def tier_agreement(pairs):
    """pairs = [(tier 中文, value), ...] → ρ，已取反使 1 = 完全跟随能级。"""
    pairs = [(TIER_RANK[t], v) for t, v in pairs if t in TIER_RANK and v is not None]
    if len(pairs) < 10:
        return None
    return -spearman([p[0] for p in pairs], [p[1] for p in pairs])
