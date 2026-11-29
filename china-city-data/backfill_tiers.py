# -*- coding: utf-8 -*-
"""
把官方 2025 城市分级写入 city.tier（幂等，可反复跑）。

用法：
  python backfill_tiers.py            # 写入
  python backfill_tiers.py --dry-run  # 只看差异，不落库

做的事只有三件：
  1. 按 ccd/tiers.py 的官方名单，**整体覆盖** city.tier（不是只补空——
     历史数据里 青岛/天津 被手写成"二线"、新一线只有 9 个，与官方不符）
  2. 清掉 city_code=500200 name='县' 的空壳记录（区划表的"省直辖县级行政区划"占位）
  3. 打印分级分布与改动明细

不碰 city_metric、不碰 update_state、不改任何指标数值。
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys

from ccd import config, tiers

DB = os.path.join(config.DATA_DIR, "citydata.db")

JUNK_SQL = "SELECT city_code, name FROM city WHERE name IN ('县', '市辖区')"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DB)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    if not os.path.exists(args.db):
        print(f"找不到数据库：{args.db}")
        return 1

    con = sqlite3.connect(args.db)
    con.row_factory = sqlite3.Row
    cur = con.cursor()

    before = {r["city_code"]: (r["name"], r["tier"] or "")
              for r in cur.execute("SELECT city_code, name, tier FROM city")}
    print(f"库内城市：{len(before)}")

    planned, unmatched, unchanged, changed = {}, [], 0, []
    for code, (name, old) in before.items():
        new = tiers.tier_of(name)
        if not new:
            unmatched.append((code, name))
            continue
        planned[code] = new
        if new == old:
            unchanged += 1
        else:
            changed.append((name, old, new, tiers.rank_of(name)))

    # ---- 空壳记录 ----
    junk = [(r["city_code"], r["name"]) for r in cur.execute(JUNK_SQL)]
    junk_safe, junk_busy = [], []
    for code, name in junk:
        n = cur.execute("SELECT COUNT(*) FROM city_metric WHERE city_code=?",
                        (code,)).fetchone()[0]
        (junk_safe if n == 0 else junk_busy).append((code, name, n))

    # ---- 报告 ----
    dist = {}
    for code, t in planned.items():
        dist[t] = dist.get(t, 0) + 1
    order = [t for t, _ in tiers.TIER_LIST]
    print("写入后分级分布：",
          " / ".join(f"{t} {dist.get(t, 0)}" for t in order),
          f"，合计 {len(planned)}")

    print(f"未收录（tier 留空，不猜不插补）：{len(unmatched)}"
          + (f" → {unmatched}" if unmatched else ""))
    print(f"无变化 {unchanged}，有变化 {len(changed)}")
    for name, old, new, rank in changed:
        print(f"  {name}: {old or '（空）'} → {new}（全国第 {rank}）")

    if junk_safe:
        print(f"待清理空壳记录 {len(junk_safe)} 条：{[(c, n) for c, n, _ in junk_safe]}")
    if junk_busy:
        print(f"⚠️  这些占位记录仍有指标数据，**不删**，请人工确认：{junk_busy}")

    if args.dry_run:
        print("\n--dry-run：未落库")
        return 0

    # ---- 落库 ----
    cur.executemany("UPDATE city SET tier=? WHERE city_code=?",
                    [(t, c) for c, t in planned.items()])
    for code, name, _ in junk_safe:
        cur.execute("DELETE FROM city WHERE city_code=?", (code,))
    con.commit()

    total = cur.execute("SELECT COUNT(*) FROM city").fetchone()[0]
    filled = cur.execute("SELECT COUNT(*) FROM city WHERE tier<>''").fetchone()[0]
    print(f"\n完成。城市总数 {total}，有分级 {filled}，缺口 {total - filled}")
    con.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
