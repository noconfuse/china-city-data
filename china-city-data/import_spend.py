#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""把「居民人均消费支出八大类」导入 city_metric。

数据来源只有一个入口：`data/spend_seed.json`。每条记录都是对着 gov.cn /
省统计局原文逐项抄下来的，带 URL 与文号线索，不允许任何推算。

三条硬规则（downstream 全部依赖它们）：

1. **完整性硬校验** `0.98 <= sum(8类) / 总支出 <= 1.02`
   公报普遍自注"分项因四舍五入与合计不等"，留 2% 余量。
   不满足 → 整条不入库，只打印出来等人核。**绝不插补缺失类目。**

2. **只用「全体居民」口径。** 城镇/农村分列的数据可以单独存，但必须显式声明
   `scope`，且不得与全体口径混在一起。禁止用城乡加权合成全体 ——
   权重需要常住人口城乡结构，权重错一处整列不可比。

3. **期号写成 `YYYY-12`**，代表全年。裸 `2025` 会让 freshness 的
   年份-月份正则解析失败，退化成"不判定"，每次更新都会白跑。

用法：
    python import_spend.py --dry-run     # 只校验不写库
    python import_spend.py               # 校验 + 写库
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

from ccd import config, tiers

SEED = Path(__file__).parent / "data" / "spend_seed.json"
# 第二套口径（城镇常住居民）。两套分开存文件，避免有人手一抖把城镇值粘进全体居民里。
SEED_URBAN = Path(__file__).parent / "data" / "spend_urban_seed.json"

# 八大类的顺序与代码，顺序固定 —— 官方就是这个次序，不要重排
ITEMS = [
    ("food", "食品烟酒"),
    ("clothing", "衣着"),
    ("housing", "居住"),
    ("household", "生活用品及服务"),
    ("transport", "交通通信"),
    ("edu_culture", "教育文化娱乐"),
    ("health", "医疗保健"),
    ("other", "其他用品及服务"),
]

TOL = (0.98, 1.02)

# 全体居民口径的声明词。缺了就无法确认这八项到底是「全体」还是「农村」——
# 有些市只发布城镇/农村两套口径，把农村那套误填进全体居民列时，
# 八项和=总额、收入四项和=可支配收入 两道恒等式照样成立，常规校验抓不住。
ALL_CALIBER_WORDS = ("全体居民", "全市居民", "全体常住居民", "城乡居民住户", "全体居民住户")


def caliber_declared(rec: dict) -> bool:
    """全体居民口径的记录，source_ref 里必须写明口径。

    城镇口径的记录由 spend_urban_seed.json 独立存放，本身就是城镇，
    不需要额外声明（caliber 字段已经保证了它落到 spend_urban.* 前缀）。
    """
    cal = (rec.get("caliber") or "all").lower()
    if cal in ("urban", "城镇", "城镇常住居民"):
        return True
    ref = rec.get("source_ref") or ""
    return any(w in ref for w in ALL_CALIBER_WORDS)


def norm_city(name: str) -> str:
    """与 tiers 同一套归一化，保证「恩施土家族苗族自治州」这类能对上。"""
    return tiers.norm(name)


def load_cities(conn):
    rows = conn.execute("SELECT city_code, name FROM city WHERE is_active=1").fetchall()
    out = {}
    for code, name in rows:
        out[norm_city(name)] = (code, name)
    return out


def check(rec: dict) -> tuple[bool, str, float]:
    """完整性校验。返回 (是否通过, 说明, 分项合计/总支出)。"""
    items = rec.get("items") or {}
    total = rec.get("total")
    if not total:
        return False, "缺总支出", 0.0
    missing = [zh for code, zh in ITEMS if items.get(code) is None]
    s = sum(v for v in items.values() if v is not None)
    ratio = s / total if total else 0.0
    if missing:
        return False, f"缺 {len(missing)} 类（{'、'.join(missing)}），分项和 {s} vs 总 {total}（{ratio:.1%}）", ratio
    if not (TOL[0] <= ratio <= TOL[1]):
        return False, f"分项和 {s} 与总支出 {total} 相差 {ratio - 1:+.1%}，超出 ±2%", ratio
    if not caliber_declared(rec):
        return False, ("口径声明缺失：全体居民口径必须在 source_ref 里写明「全体居民」"
                       "（有些市只发布城镇/农村两套口径，把农村那套误填成全体，"
                       "两道恒等式照样成立，常规校验抓不住）"), ratio
    return True, f"完整，分项和/总支出 = {ratio:.3f}", ratio


def metric_prefix(rec: dict) -> str:
    """口径决定指标前缀。

    2026-10-18 用户拍板「双口径并列」：全体居民与城镇常住居民各成一套指标，
    **在数据层就不共用 metric_code** —— 这样任何按 `spend.%` 做的排行/聚合
    都不可能误纳城镇行，混排不是靠展示层自律，而是写不进去。
    """
    cal = (rec.get("caliber") or "all").lower()
    if cal in ("all", "全体", "全体居民"):
        return "spend"
    if cal in ("urban", "城镇", "城镇常住居民"):
        return "spend_urban"
    raise ValueError(f"未知口径 caliber={rec.get('caliber')!r}（只接受 all / urban）")


def write_rec(conn, code: str, rec: dict) -> int:
    """写一条记录，返回写入行数。"""
    src = rec["source"]
    ref = rec.get("source_ref", "")
    period = rec["period"]
    scope = rec.get("scope", "全体居民" if metric_prefix(rec) == "spend" else "城镇常住居民")
    prefix = metric_prefix(rec)
    ts = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    n = 0
    total = rec["total"]
    for key, val in [("total", total)] + [(k, rec["items"].get(k)) for k, _ in ITEMS]:
        if val is None:
            continue
        conn.execute(
            """INSERT INTO city_metric
                 (city_code, metric_code, period, value, confidence,
                  source_id, source_ref, collected_at)
               VALUES (?,?,?,?,?,?,?,?)
               ON CONFLICT(city_code, metric_code, period) DO UPDATE SET
                 value=excluded.value, confidence=excluded.confidence,
                 source_id=excluded.source_id, source_ref=excluded.source_ref""",
            (code, f"{prefix}.{key}", period, float(val), "high", src,
             f"{ref}｜{scope}" if scope != "全体居民" else ref, ts),
        )
        n += 1
    # 可支配收入与消费八项同表同源，一起抄不算推算。
    # 全体口径写 income.disposable，城镇写 income_urban.disposable ——
    # 两套 metric_code 严格隔离，和 spend / spend_urban 前缀一个道理。
    # 2026-11-25 修复：此前只写城镇分支，全体 seed 的 61 条官方收入被静默丢弃。
    income = rec.get("income")
    if income is not None:
        income_code = ("income_urban.disposable" if prefix == "spend_urban"
                       else "income.disposable")
        conn.execute(
            """INSERT INTO city_metric
                 (city_code, metric_code, period, value, confidence,
                  source_id, source_ref, collected_at)
               VALUES (?,?,?,?,?,?,?,?)
               ON CONFLICT(city_code, metric_code, period) DO UPDATE SET
                 value=excluded.value, confidence=excluded.confidence,
                 source_id=excluded.source_id, source_ref=excluded.source_ref""",
            (code, income_code, period, float(income), "high", src,
             f"{ref}｜{scope}", ts),
        )
        n += 1
    return n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    if not SEED.exists():
        sys.exit(f"种子文件不存在：{SEED}")
    records = {}
    for path in (SEED, SEED_URBAN):
        if not path.exists():
            continue
        part = json.loads(path.read_text(encoding="utf-8"))
        # 两套口径各写各的文件，同名城市不会互相覆盖；这里合并成 {口径: {城市: 记录}}
        for name, rec in (part.get("cities") or {}).items():
            records.setdefault(name, [])
            records[name].extend(rec if isinstance(rec, list) else [rec])

    conn = sqlite3.connect(config.DB_PATH)
    by_name = load_cities(conn)

    ok, bad, unmatched, rows = [], [], [], 0
    for name, recs in records.items():
        key = norm_city(name)
        if key not in by_name:
            unmatched.append(name)
            continue
        for one in recs:
            good, why, ratio = check(one)
            label = f"{name}@{one.get('period')}[{(one.get('caliber') or 'all')}]"
            if not good:
                bad.append((label, why))
                continue
            ok.append((label, why))
            if not args.dry_run:
                rows += write_rec(conn, by_name[key][0], one)

    if not args.dry_run:
        conn.commit()

    print(f"种子 {len(records)} 城 · 记录 {len(ok)} 条通过 · {len(bad)} 条不合格 · {len(unmatched)} 城未匹配")
    if args.dry_run:
        print("（dry-run，未写库）\n")
    else:
        print(f"写入 {rows} 行\n")

    if unmatched:
        print("未匹配城市名（库内无此城，检查写法）：")
        for n in unmatched:
            print("  ", n)
        print()
    if bad:
        print("不合格（未入库，需人工核对原文）：")
        for n, why in bad:
            print(f"   {n}: {why}")
        print()

    # 库内现有覆盖（两种口径分开统计，绝不合并 —— 合并出来的数字没有意义）
    for prefix, label in (("spend", "全体居民"), ("spend_urban", "城镇常住居民")):
        have = conn.execute(
            """SELECT COUNT(DISTINCT city_code) FROM city_metric
               WHERE metric_code=? AND value IS NOT NULL""",
            (f"{prefix}.total",),
        ).fetchone()[0]
        # 一城可能挂多期（2025 公报 + 2024 年鉴），必须按 (城市, 期号) 分组，
        # 否则同一城两期共 16 条会被判成"不齐全"。
        full = conn.execute(
            """SELECT COUNT(*) FROM (
                 SELECT city_code, period FROM city_metric
                 WHERE metric_code LIKE ? AND metric_code<>?
                   AND value IS NOT NULL
                 GROUP BY city_code, period HAVING COUNT(*)=8)""",
            (f"{prefix}.%", f"{prefix}.total"),
        ).fetchone()[0]
        print(f"库内【{label}】：有总支出 {have} 城，(城市,期号) 八大类齐全 {full} 组")
    conn.close()


if __name__ == "__main__":
    main()
