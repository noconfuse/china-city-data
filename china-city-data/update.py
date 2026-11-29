#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
增量更新脚本
============
只更新"到期"的数据集，而不是无脑全量重跑。

调度逻辑：
  * update_state 维护两套水位：成功水位（last_success_at / last_period）与
    尝试水位（last_attempt_at / last_attempt_ok）
  * v_job_due 按各数据集自身的 cadence 判断是否到期；
    上次没抓全的会不等周期直接重试（retry_pending），连败达上限后停止自动重试
  * 只有"完整成功"才推进成功水位与增量游标 —— 没抓到不会伪装成已更新，
    缺的数据在下一轮被自动补齐
  * 到期之后还要过第二道闸：期号新鲜度（ccd/freshness.py）。
    期号仍覆盖应有最新期 → 本轮跳过抓取，不去打扰上游
  * 调度语义与运维含义详见 DATA_OPS.md「尝试水位与成功水位」
  * 幂等：即使重复运行，同 (city, metric, period) 也是覆盖写，值变化会自动留痕

典型 cron 编排：
  python update.py                 # 每小时跑一次，只有到期的数据集会真正执行
  python update.py --status        # 只看到期情况，不采集
  python update.py --job poi --force

用法：
  python update.py [--job CODE] [--force] [--dry-run] [--status] [--db PATH]
"""
import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from ccd import config, db, freshness                       # noqa: E402
from ccd.collectors import COLLECTORS, Ctx                    # noqa: E402
from ccd.registry import JOB_BY_CODE                          # noqa: E402

# 支持 since_period 增量语义的数据集（其余每次都是整份快照重写）
INCREMENTAL = {"housing"}


def show_status(conn):
    print(f"{'数据集':<11}{'周期':<10}{'上次成功':<12}{'上次尝试':<12}{'结果':<8}"
          f"{'到期':>5}{'超期':>5}{'滞后':>5}  期号 / 备注")
    for r in db.job_status(conn):
        ok = r["last_attempt_ok"]
        res = "-" if ok is None else ("成功" if ok else "未抓全")
        job = JOB_BY_CODE.get(r["job_code"])
        # 滞后以"数据期号"为准，不看抓取时间（抓取时间会被快照重写刷新）
        lag = None
        if job is not None:
            lag = freshness.lag_text(r["last_period"], job.period_kind)
        note = f" | {r['note']}" if r.get("note") else ""
        period = r["last_period"] or "-"
        print(f"{r['job_code']:<11}{r['cadence']:<10}"
              f"{str(r['last_success_at'] or '-')[:10]:<12}"
              f"{str(r['last_attempt_at'] or '-')[:10]:<12}{res:<8}"
              f"{'是' if r['is_due'] else '否':>5}"
              f"{'是' if r['is_stale'] else '否':>5}"
              f"{'-' if lag is None else lag:>5}  {period}{note}")


def main():
    ap = argparse.ArgumentParser(description="中国城市数据仓库 · 增量更新")
    ap.add_argument("--job", action="append", default=[], help="只更新指定数据集")
    ap.add_argument("--force", action="store_true", help="忽略到期判断，强制执行")
    ap.add_argument("--dry-run", action="store_true", help="只打印计划，不采集")
    ap.add_argument("--status", action="store_true", help="只显示各数据集到期情况")
    ap.add_argument("--db", default=config.DB_PATH)
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args()

    verbose = not a.quiet
    config.ensure_dirs()
    conn = db.connect(a.db)
    db.init_schema(conn)
    db.seed_registry(conn)

    if a.status:
        print("数据集更新状态：\n")
        show_status(conn)
        rows = db.job_status(conn)
        print(f"\n到期需更新 {sum(1 for r in rows if r['is_due'])} 个"
              f" · 待补缺 {sum(1 for r in rows if r['retry_pending'])} 个"
              f" · 已超期 {sum(1 for r in rows if r['is_stale'])} 个")
        stale = [r for r in rows if r["is_stale"]]
        if stale:
            print("\n⚠️  以下数据集已超过 1.5 倍周期未成功刷新，请检查：")
            for r in stale:
                print(f"   {r['job_code']:<12}{r['days_since_success']} 天未成功"
                      f" · 上次尝试 {r['last_attempt_at'] or '从未'}"
                      f"{' · ' + r['note'] if r.get('note') else ''}")
        conn.close()
        return

    rows = db.job_status(conn)
    plan = []
    for r in rows:
        code = r["job_code"]
        if code not in COLLECTORS:
            continue
        if a.job and code not in a.job:
            continue
        if a.force or r["is_due"]:
            plan.append(r)

    print("=" * 74)
    print("中国城市数据仓库 · 增量更新 (update)")
    print(f"库文件: {a.db}  ·  模式: {'--force 全量' if a.force else '按周期判断'}")
    print("=" * 74)
    print(f"检查 {len(rows)} 个数据集，需更新 {len(plan)} 个")
    for r in plan:
        if a.force:
            why = "强制(--force)"
        elif r["retry_pending"]:
            why = f"上次未抓全（连败 {r['consecutive_failures']} 次）· 优先补缺"
        elif not r["last_success_at"]:
            why = "首次采集"
        else:
            why = (f"距上次成功 {r['days_since_success']} 天 ≥ 阈值 "
                   f"{int(r['cadence_days'])} 天")
        print(f"  · {r['job_code']:<12} {why}")

    if not plan:
        print("\n全部数据集均为最新，无需更新。")
        conn.close()
        return
    if a.dry_run:
        print("\n[dry-run] 未执行采集。")
        conn.close()
        return

    results = []
    for r in plan:
        code = r["job_code"]
        job = JOB_BY_CODE[code]
        tag = " · 上次未抓全，优先补缺" if r["retry_pending"] else ""
        print(f"\n[{code}] {job.title}{tag}")
        run_id = db.start_run(conn, "update", "incremental", code, "since="
                              f"{r['last_period'] if code in INCREMENTAL else '-'}")
        t0 = time.time()
        try:
            # ---- 第二道闸：期号新鲜度 ----
            # 到期只说明"该看一眼了"；期号还覆盖着应有最新期，说明上游没出新东西，
            # 这一轮就不必去抓。--force 可越过（用于验证上游或强刷）。
            verdict, lag, fresh_why = freshness.judge(
                r["last_period"], job.period_kind, grace=job.period_grace)
            if verdict == "fresh" and not a.force:
                db.finish_run(conn, run_id, "skipped", message=fresh_why)
                # 跳过 = 本轮无事可做，按成功记，避免每小时重复判定同一条
                db.mark_job(conn, code, run_id, success=True,
                            period=r["last_period"], note=f"跳过抓取：{fresh_why}")
                results.append((code, "skipped", 0, 0, 0, time.time() - t0))
                print(f"    ⏭ 跳过抓取 · {fresh_why}")
                continue

            opts = {"verbose": verbose}
            if code in INCREMENTAL and r["last_period"]:
                opts["since_period"] = r["last_period"]
            cities = db.load_cities(conn, require_geo=job.needs_geo,
                                    require_osm=job.needs_osm)
            ctx = Ctx(conn=conn, cities=cities, scope="db", options=opts)
            obs = COLLECTORS[code](ctx)
            before = conn.execute("SELECT COUNT(*) FROM city_metric").fetchone()[0]
            written, skipped = db.write_observations(conn, obs, run_id)
            after = conn.execute("SELECT COUNT(*) FROM city_metric").fetchone()[0]
            new_rows = after - before
            changed = conn.execute(
                "SELECT COUNT(*) FROM city_metric_rev WHERE run_id=?", (run_id,)
            ).fetchone()[0]
            n_fail = len(ctx.failures)
            success, _, reason = db.judge_attempt(len(cities), n_fail, written)
            status = "ok" if success else ("empty" if written == 0 else "partial")
            last_period = max((o.period for o in obs), default=r["last_period"])
            detail = f"new={new_rows} changed={changed} {time.time() - t0:.0f}s"
            if n_fail:
                detail += f" | 未成功 {n_fail}: " + ", ".join(ctx.failures[:8])
            db.finish_run(conn, run_id, status, items_ok=len(cities) - n_fail,
                          items_failed=n_fail, rows_written=written,
                          rows_skipped=skipped, message=detail)
            # 只有完整成功才推进成功水位与增量游标；否则只记尝试水位，下轮自动重试
            db.mark_job(conn, code, run_id, success=success,
                        period=(last_period if success else None), note=reason)
            results.append((code, status, written, new_rows, changed, time.time() - t0))
            print(f"    {'✓' if success else '△'} 写入 {written} 行 · "
                  f"新增期次 {new_rows} 行 · 值变更留痕 {changed} 条")
            if reason:
                print(f"      ⚠ {reason}")

        except Exception as e:                        # noqa: BLE001
            db.finish_run(conn, run_id, "failed", message=f"{type(e).__name__}: {e}")
            db.mark_job(conn, code, run_id, success=False,
                        note=f"{type(e).__name__}: {e}")
            results.append((code, "failed", 0, 0, 0, time.time() - t0))
            print(f"    ✗ 失败: {type(e).__name__}: {e}")

    print("\n" + "=" * 74)
    print(f"{'数据集':<12}{'状态':<8}{'写入':>9}{'新增':>8}{'留痕':>8}{'耗时':>9}")
    for code, st, w, n, c, dt in results:
        print(f"{code:<12}{st:<8}{w:>9,}{n:>8,}{c:>8,}{dt:>8.0f}s")

    print("\n更新后的数据集状态：\n")
    show_status(conn)
    conn.close()


if __name__ == "__main__":
    main()
