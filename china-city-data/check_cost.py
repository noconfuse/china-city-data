#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
成本数据可信度复查（只读，不写库、不改任何数值）
=================================================
起因：页面把郑州健身房月费 540 元排在 19 城第一，高于上海 425 元，而郑州
其余 13 项成本全部排在 15~19 名（房租只有上海的 24%）。这种矛盾在现实中
无法解释，追查后确认是上游 Numbeo 众包样本过少所致 —— 不是采集或换算错误，
库里存的就是上游原值。

本脚本不修改数据，只回答一个问题：**哪些值在自身上下文里站不住**。

三种互补的判据
--------------
1. 跨指标一致性（主判据）
   一个城市的各项成本应当同涨同落。用该城在"本地服务类"指标（房租、餐饮、
   健身、宽带）上的百分位中位数作为它的"成本水位"，再看单项偏离多远。
   只对本地服务类做，因为**可贸易商品不适用**：大米在昆明、西安偏贵是
   真实的（非产区 + 运输），鸡蛋在桂林偏贵同理，拿它当异常会误伤。

2. 多城共用同一数值（辅助判据）
   真实采样不可能让 4 个城市报到小数点后两位完全相同。出现即说明上游
   存在按组填充，被填充的城市并没有自己的观测。

3. 与城市能级倒挂（辅助判据）
   本地服务价格应与城市能级弱单调。三线贵过一线即为可疑。

用法：
    python check_cost.py               # 全部可疑点
    python check_cost.py --dev 0.45    # 收紧阈值（默认 0.55）
    python check_cost.py --quiet       # 仅打印结论与计数
退出码：0 未发现可疑点 · 1 发现可疑点（可用于 CI / 定时巡检）
"""
import argparse
import os
import sqlite3
import sys
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ccd.config as config                                    # noqa: E402

# 本地服务：价格由当地人力/租金决定，应当跟随城市能级。
# 刻意**不含** cost.price_sqm_centre —— 房产是资产价格，受旅游与投资驱动，
# 三亚贵过西安是真实情况，用能级判断会大量误伤。
LOCAL_SERVICE = {
    "cost.rent_1br_centre", "cost.rent_1br_outside",
    "cost.rent_3br_centre",
    "cost.meal_midrange_2p", "cost.meal_inexpensive",
    "cost.gym_monthly", "cost.broadband_monthly",
}
# 城市能级 → 序号，用于倒挂检测。五线必须在内，否则会被默认成最低级。
TIER_RANK = {"一线": 1, "新一线": 2, "二线": 3, "三线": 4, "四线": 5, "五线": 6}


def load(conn):
    rows = conn.execute("""
        select ci.name city, ci.tier, m.metric_code, m.name_zh, cm.value
        from city_metric cm
        join metric m  on m.metric_code = cm.metric_code
        join city   ci on ci.city_code  = cm.city_code
        where m.category = 'cost' and cm.confidence <> 'low'
    """).fetchall()
    by_metric = defaultdict(dict)
    names = {}
    tiers = {}
    for city, tier, code, name, val in rows:
        by_metric[code][city] = val
        names[code] = name
        tiers[city] = tier
    return by_metric, names, tiers


def pct_ranks(by_metric):
    """指标内百分位：0 = 最便宜，1 = 最贵。"""
    out = {}
    for code, d in by_metric.items():
        srt = sorted(d.items(), key=lambda kv: kv[1])
        n = len(srt)
        for i, (city, _) in enumerate(srt):
            out[(code, city)] = i / (n - 1) if n > 1 else 0.5
    return out


def city_level(pct, local_codes, city):
    """该城的"成本水位"：本地服务类指标百分位的中位数。"""
    vals = sorted(pct[(c, city)] for c in local_codes if (c, city) in pct)
    return vals[len(vals) // 2] if vals else None


def find_outliers(by_metric, names, tiers, dev_limit):
    pct = pct_ranks(by_metric)
    local_codes = [c for c in by_metric if c in LOCAL_SERVICE]
    cities = sorted({c for d in by_metric.values() for c in d})

    # --- 判据 1：跨指标一致性 ---
    consistency = []
    for city in cities:
        lv = city_level(pct, local_codes, city)
        if lv is None:
            continue
        for code in local_codes:
            if (code, city) not in pct:
                continue
            dev = pct[(code, city)] - lv
            if abs(dev) >= dev_limit:
                consistency.append({
                    "city": city, "tier": tiers.get(city), "code": code,
                    "name": names[code], "value": by_metric[code][city],
                    "pct": pct[(code, city)], "level": lv, "dev": dev,
                })
    consistency.sort(key=lambda r: -abs(r["dev"]))

    # --- 判据 2：多城共用同一数值 ---
    shared = []
    for code, d in by_metric.items():
        groups = defaultdict(list)
        for city, v in d.items():
            groups[round(v, 4)].append(city)
        for v, cities_same in groups.items():
            if len(cities_same) >= 2:
                shared.append({"code": code, "name": names[code],
                               "value": v, "cities": sorted(cities_same)})
    shared.sort(key=lambda r: (-len(r["cities"]), r["name"]))

    # --- 判据 3：与城市能级倒挂 ---
    # 阈值放到 40%：三亚这类旅游城市的房租天然贵，小幅倒挂是真实情况。
    #
    # ⚠️ 这里踩过一次坑：早先只输出"能级高却明显更便宜"的**城市对**，在只覆盖
    # 19 城时能跑出 7 对；337 城 + 全量 tier 之后同类输出 469 对 —— 不是判据失灵，
    # 而是成对比较本身会**组合爆炸**（90 城 × 20 指标 ≈ 8 万个配对，0.6% 命中），
    # 一个坏值就能配出几十对，排在前面的永远是同一个坏值。这种清单没法照着做事。
    #
    # 所以真正要回答的不是"哪两座城市反常"，而是"**哪个指标压根不跟城市能级走**"：
    # 对每个指标算 tier 序号与数值的 Spearman 秩相关，ρ 低 = 这个指标解释不了
    # 城市差异，不能用来撑"精确选城"。这一条是城市级的，输出只有 20 行，可执行。
    inverted = []
    for code in local_codes:
        d = {k: v for k, v in by_metric[code].items() if tiers.get(k)}
        for a, va in d.items():
            for b, vb in d.items():
                if TIER_RANK.get(tiers.get(a), 9) + 1 < TIER_RANK.get(tiers.get(b), 9):
                    # a 的能级明显高于 b，却便宜四成以上
                    if va < vb * 0.60:
                        inverted.append({
                            "code": code, "name": names[code],
                            "cheap": (a, tiers.get(a), va),
                            "pricey": (b, tiers.get(b), vb),
                        })
    inverted.sort(key=lambda r: r["cheap"][2] / r["pricey"][2])

    # --- 判据 3b：指标级的能级一致性（这才是可执行的那个） ---
    # 符号约定：TIER_RANK 一线=1 … 五线=6，城市越小序号越大；而城市越小通常越便宜。
    # 所以"跟随能级"在原始 Spearman 里是**负**相关，这里取反，让 1 = 完全跟随能级。
    # （第一版忘了取反，把房租 ρ=-0.59 判成"与能级无关"，差点把好数据判死。）
    agreement = []
    for code, d in by_metric.items():
        pairs = [(TIER_RANK[tiers[c]], v) for c, v in d.items() if tiers.get(c)]
        if len(pairs) < 10:
            continue
        rho = -spearman([p[0] for p in pairs], [p[1] for p in pairs])
        n_inv = len({r["cheap"][0] for r in inverted if r["code"] == code} |
                    {r["pricey"][0] for r in inverted if r["code"] == code})
        agreement.append({"code": code, "name": names[code], "rho": rho,
                          "n": len(pairs), "n_city": n_inv,
                          "local": code in LOCAL_SERVICE})
    agreement.sort(key=lambda r: -r["rho"])

    return consistency, shared, inverted, agreement


def spearman(xs, ys):
    """兼容旧调用：实现已抽到 ccd/stats.py（前端导出也要用同一份）。"""
    from ccd.stats import spearman as _s
    return _s(xs, ys)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dev", type=float, default=0.55,
                    help="一致性偏离阈值，默认 0.55（即偏离该城水位半个榜单）")
    ap.add_argument("--db", default=config.DB_PATH)
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    if not os.path.exists(args.db):
        raise SystemExit(f"库不存在：{args.db}\n先跑 bootstrap.py")
    conn = sqlite3.connect(args.db)
    by_metric, names, tiers = load(conn)
    consistency, shared, inverted, agreement = find_outliers(
        by_metric, names, tiers, args.dev)

    print(f"成本数据复查 · {len(by_metric)} 个指标 · "
          f"本地服务类 {len([c for c in by_metric if c in LOCAL_SERVICE])} 个")
    print("（只读检查，不修改任何数值）\n")

    # 判据 1
    print(f"① 跨指标一致性：偏离该城水位 ≥ {args.dev:.0%} 的单点 {len(consistency)} 个")
    if consistency and not args.quiet:
        print(f"   {'城市':<7}{'能级':<7}{'指标':<20}{'值':>9}  {'该指标':>6}{'该城水位':>8}{'偏离':>7}")
        for r in consistency:
            print(f"   {r['city']:<7}{str(r['tier'] or '-'):<7}{r['name'][:18]:<20}"
                  f"{r['value']:>9.2f}  {r['pct']:>6.0%}{r['level']:>8.0%}{r['dev']:>+7.0%}")
    print()

    # 判据 2
    print(f"② 多城共用同一数值：{len({r['code'] for r in shared})} 个指标出现，共 {len(shared)} 组")
    if shared and not args.quiet:
        for r in shared:
            print(f"   {r['name'][:18]:<20}{r['value']:>9.2f}  ← {len(r['cities'])} 城："
                  f"{'、'.join(r['cities'])}")
    print()

    # 判据 3
    print(f"③ 能级倒挂（低能级贵出 67% 以上）：{len(inverted)} 对"
          f"（涉及 {len({r['cheap'][0] for r in inverted} | {r['pricey'][0] for r in inverted})} 座城市）")
    if inverted and not args.quiet:
        for r in inverted[:5]:
            a, ta, va = r["cheap"]
            b, tb, vb = r["pricey"]
            print(f"   {r['name'][:18]:<20}{a}({ta}) {va:.2f} < {b}({tb}) {vb:.2f}"
                  f"   ({va / vb:.0%})")
        print("   …成对清单只作证据留档：一个坏值能配出几十对，排序没有决策价值。"
              "要看的是下面这张指标级表。")
    print()

    # 判据 3b：指标级
    print("③b 每个指标与城市能级的秩相关（ρ = 1 完全跟随能级，ρ ≈ 0 与能级无关）")
    print(f"   {'指标':<20}{'样本':>5}{'ρ':>7}  结论")
    for r in agreement:
        if r["rho"] >= 0.50:
            verdict = "跟随能级，可用于跨城比较"
        elif r["rho"] >= 0.30:
            verdict = "弱跟随，只能看大致档次"
        else:
            verdict = "与能级无关，不能用来选城"
        flag = "  [本地服务]" if r["local"] else ""
        print(f"   {r['name'][:18]:<20}{r['n']:>5}{r['rho']:>7.2f}  {verdict}{flag}")
    print()

    print("注：本脚本只指出「可疑」，不下结论。判据 1 已排除可贸易商品（米、蛋、奶、肉），"
          "因为它们在西部偏贵是真实的。")
    bad = len(consistency) or len(shared) or len(inverted)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
