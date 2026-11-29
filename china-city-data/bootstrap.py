#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
一次性全量初始化脚本
====================
从零建立中国城市数据仓库：建表 → 注册数据字典 → 城市维表 → 各维度全量采集。

用法：
  python bootstrap.py                      # 默认 seed 范围（20 城）全量采集
  python bootstrap.py --scope all           # 全国地级市（首次会做坐标地理编码，耗时较长）
  python bootstrap.py --only climate --only air
  python bootstrap.py --skip poi            # 跳过最慢的 POI 采集
  python bootstrap.py --db /tmp/test.db     # 指定库文件

设计要点：
  * 任务之间**相互隔离**：任一维度失败不影响其他维度，失败会写进 ingest_run 并在结尾汇总
  * 全程幂等：重复执行结果一致（同 (city, metric, period) 覆盖写，变更自动留痕）
"""
import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from ccd import config, db                                  # noqa: E402
from ccd.collectors import COLLECTORS, Ctx                   # noqa: E402
from ccd.registry import JOB_BY_CODE, JOBS                   # noqa: E402

ORDER = ["admin", "housing", "climate", "air", "cost", "proximity", "poi"]


def main():
    ap = argparse.ArgumentParser(description="中国城市数据仓库 · 全量初始化")
    ap.add_argument("--scope", default=config.DEFAULT_SCOPE, choices=["seed", "all"],
                    help="城市范围：seed=20 城（默认），all=全国地级市")
    ap.add_argument("--only", action="append", default=[],
                    help="只跑指定数据集，可重复；默认全部")
    ap.add_argument("--skip", action="append", default=[], help="跳过指定数据集")
    ap.add_argument("--db", default=config.DB_PATH, help="SQLite 库路径")
    ap.add_argument("--city", action="append", default=[],
                    help="只处理指定城市（行政区划代码或城市名），可重复；用于定向补齐缺口")
    ap.add_argument("--no-resume", action="store_true",
                    help="忽略断点续跑，强制重采（如修正采集逻辑后刷新数据）")
    ap.add_argument("--quiet", action="store_true", help="减少输出")
    a = ap.parse_args()

    verbose = not a.quiet
    config.ensure_dirs()
    conn = db.connect(a.db)

    print("=" * 74)
    print("中国城市数据仓库 · 全量初始化 (bootstrap)")
    print(f"库文件 : {a.db}")
    print(f"城市范围: {a.scope}")
    print("=" * 74)

    # ---- 0. 建表 + 注册数据字典 ------------------------------------------
    db.init_schema(conn)
    added, dropped = db.migrate(conn)
    if added:
        print(f"\n结构迁移：补齐缺失列 {', '.join(added)}")
    if dropped:
        print(f"\n结构迁移：清理已废弃列 {', '.join(dropped)}")
    db.seed_registry(conn, verbose=verbose)
    print(f"\n[0] 数据字典已就绪 · 指标 {conn.execute('SELECT COUNT(*) FROM metric').fetchone()[0]} 条"
          f" · 数据源 {conn.execute('SELECT COUNT(*) FROM source').fetchone()[0]} 条")

    jobs = [j for j in ORDER if j in COLLECTORS]
    if a.only:
        jobs = [j for j in jobs if j in a.only]
    jobs = [j for j in jobs if j not in a.skip]

    t_all = time.time()
    results = []

    for code in jobs:
        job = JOB_BY_CODE[code]
        print(f"\n[{code}] {job.title}  (cadence={job.cadence}, source={job.source_id})")
        run_id = db.start_run(conn, "bootstrap", "full", code, f"scope={a.scope}")
        t0 = time.time()
        try:
            ctx = Ctx(conn=conn, cities=db.load_cities(
                conn, require_geo=job.needs_geo, require_osm=job.needs_osm),
                scope=a.scope, options={"verbose": verbose,
                                        "no_resume": a.no_resume})
            if a.city:
                want = set(a.city)
                ctx.cities = [c for c in ctx.cities
                              if c.city_code in want or c.name in want]
                if not ctx.cities:
                    raise RuntimeError(f"未匹配到城市: {', '.join(a.city)}")
            if not ctx.cities and code != "admin":
                raise RuntimeError("无可用城市（请先跑 admin）")

            obs = COLLECTORS[code](ctx)
            written, skipped = db.write_observations(conn, obs, run_id)

            n_fail = len(ctx.failures)
            success, _, reason = db.judge_attempt(len(ctx.cities), n_fail, written)
            status = "ok" if success else ("empty" if written == 0 else "partial")
            last_period = max((o.period for o in obs), default=None)
            detail = f"{time.time() - t0:.0f}s"
            if n_fail:
                detail += f" | 未成功 {n_fail}: " + ", ".join(ctx.failures[:8])
            db.finish_run(conn, run_id, status, items_ok=len(ctx.cities) - n_fail,
                          items_failed=n_fail, rows_written=written,
                          rows_skipped=skipped, message=detail)
            # 只有完整成功才推进成功水位；否则只记尝试水位，缺的留给下一轮
            db.mark_job(conn, code, run_id, success=success,
                        period=(last_period if success else None), note=reason)
            results.append((code, status, written, time.time() - t0))
            print(f"    {'✓' if success else '△'} 写入 {written} 行（跳过 {skipped}）")
            if reason:
                print(f"      ⚠ {reason}")

        except Exception as e:                        # noqa: BLE001
            db.finish_run(conn, run_id, "failed", message=f"{type(e).__name__}: {e}")
            db.mark_job(conn, code, run_id, success=False,
                        note=f"{type(e).__name__}: {e}")
            results.append((code, "failed", 0, time.time() - t0))
            print(f"    ✗ 失败: {type(e).__name__}: {e}")

    # ---- 汇总 -------------------------------------------------------------
    print("\n" + "=" * 74)
    print("初始化完成")
    print("=" * 74)
    print(f"{'数据集':<12}{'状态':<8}{'写入行数':>10}{'耗时':>10}")
    for code, st, n, dt in results:
        print(f"{code:<12}{st:<8}{n:>10,}{dt:>9.0f}s")
    print(f"{'合计':<20}{sum(r[2] for r in results):>10,}{time.time() - t_all:>9.0f}s")

    print("\n数据集健康度（数据集粒度 · delivery_status 决定能否对外交付）：")
    print(f"  {'数据集':<10}{'指标':>5}{'覆盖城':>9}{'行数':>10}{'最新期':>21}"
          f"{'low':>6}{'est':>5}{'缺指标':>7}  状态")
    for r in db.dataset_health(conn):
        cov = (f"{r['cities_min']}" if r["cities_min"] == r["cities_max"]
               else f"{r['cities_min']}-{r['cities_max']}")
        print(f"  {r['category']:<10}{r['metric_count']:>5}{cov:>9}{r['rows_total']:>10,}"
              f"{str(r['period_max']):>21}{r['rows_low']:>6}{r['rows_estimated']:>5}"
              f"{r['metrics_incomplete']:>7}  {r['delivery_status']}")

    health = db.metric_health(conn)
    blocked = [r for r in health if r["confidence_worst"] == "low"]
    if blocked:
        print("\n  ⚠️  不可对外输出的指标（confidence=low，需先换源）：")
        for r in blocked:
            print(f"     {r['metric_code']:<26}{r['name_zh']:<20}"
                  f"{r['rows_low']:>4} 行  source={r['source_id']}")
    n_city = conn.execute("SELECT COUNT(*) FROM city WHERE is_active=1").fetchone()[0]
    incomplete = [r for r in health if r["cities_covered"] < n_city]
    if incomplete:
        print(f"\n  覆盖不满 {n_city} 城的指标（交付时须标出缺口）：")
        for r in incomplete:
            print(f"     {r['metric_code']:<26}{r['name_zh']:<20}{r['cities_covered']} 城")

    total = conn.execute("SELECT COUNT(*) FROM city_metric").fetchone()[0]
    size = os.path.getsize(a.db) / 1024 / 1024 if os.path.exists(a.db) else 0
    print(f"\n事实表总计 {total:,} 行 · 库文件 {size:.1f} MB")
    conn.close()


if __name__ == "__main__":
    main()
