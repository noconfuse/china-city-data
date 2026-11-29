# -*- coding: utf-8 -*-
"""
期号新鲜度：判断"数据本身是不是还没过期"，而不是"我上次什么时候抓的"。
=========================================================================

为什么不看抓取时间
------------------
`city_metric.collected_at` 记录的是"我上次碰它"，快照重写会刷新它（UPSERT）。
库里现成的反例：cost 的期号停在 SNAP:2024-09，collected_at 却是昨天。
拿抓取时间判新鲜度，会得出"很新鲜"的错误结论。

为什么不做"预期发布日历"
------------------------
维护统计局发布节奏、春节错位、上游改版，成本高且这份日历自身会腐烂。
这里只用一条必然成立的事实：

    上游不可能发布比「今天所处期」更晚的期号。

于是：应有期号 = 按 period_kind 折算的上一期；滞后 = 应有期号 - 数据期号。

适用范围（重要）
----------------
只对"期号由上游给定"的数据集有效。poi 的 period 是自己写库时的日期
（SNAP:2026-10-16），用它判断等于自己证明自己 —— 那样 POI 会永远"新鲜"，
70 分钟的任务永远不跑。所以这类数据集必须把 period_kind 留空，不启用判定。
"""
import re
from datetime import date, timedelta

KIND_MONTH = "month"          # 期号形如 2026-08 / SNAP:2024-09
KIND_YEAR = "year"            # 期号形如 CLIM:2016-2025-12（取末尾年份）
KIND_WINDOW_END = "window_end"  # 期号形如 R12M:2026-10-09（取末尾日期）

# 各 kind 的滞后单位，仅用于生成人话
_UNIT = {KIND_MONTH: "期", KIND_YEAR: "年", KIND_WINDOW_END: "天"}

_PAT = re.compile(r"(?<!\d)(\d{4})-(\d{2})(?:-(\d{2}))?(?!\d)")


def _tail(period):
    """从任意形态的期号里抠出最后一段 年-月(-日)。"""
    if not period:
        return None
    found = _PAT.findall(str(period))
    if not found:
        return None
    y, m, d = found[-1]
    return int(y), int(m), int(d or 1)


def _index(period, kind):
    """把期号归一成可比较的整数序号。无法解析返回 None。"""
    t = _tail(period)
    if t is None:
        return None
    y, m, d = t
    if kind == KIND_MONTH:
        return y * 12 + m
    if kind == KIND_YEAR:
        return y
    if kind == KIND_WINDOW_END:
        return date(y, m, d).toordinal()
    return None


def _expected(kind, today):
    """按 kind 折算"此刻上游最可能已发布的最新期"序号。"""
    if kind == KIND_MONTH:
        return today.year * 12 + today.month - 1      # 上一自然月
    if kind == KIND_YEAR:
        return today.year - 1                          # 上一整年
    if kind == KIND_WINDOW_END:
        return today.toordinal()                       # 滚动窗口应到当天
    return None


def judge(period, kind, today=None, grace=0):
    """判定期号新鲜度。

    返回 (verdict, lag, text)：
      verdict = 'fresh'   滞后 <= grace，本轮可以跳过抓取
                'stale'   滞后 >  grace，应当抓取
                'unknown' 该数据集不适用期号判定（kind 为空 / 期号无法解析）
    """
    if not kind:
        return "unknown", None, "期号不来自上游，不适用期号判定"
    today = today or date.today()
    cur = _index(period, kind)
    exp = _expected(kind, today)
    if cur is None:
        return "unknown", None, f"期号 {period!r} 无法解析"
    lag = exp - cur
    unit = _UNIT.get(kind, "")
    if lag <= grace:
        return "fresh", lag, f"期号 {period} 已是最新（落后 {lag}{unit}，允许 {grace}{unit}）"
    return "stale", lag, f"期号 {period} 落后 {lag}{unit}，需抓取"


def lag_text(period, kind, today=None):
    """只取滞后数，供表格展示；不适用时返回 None。"""
    if not kind:
        return None
    today = today or date.today()
    cur = _index(period, kind)
    exp = _expected(kind, today)
    if cur is None or exp is None:
        return None
    return exp - cur
