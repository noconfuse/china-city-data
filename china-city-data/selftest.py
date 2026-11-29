#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
语义自检：验证"没抓到就不更新"的两道闸门
==========================================
改动点只有两条，但语义容易在后续迭代中被悄悄破坏，所以固化成测试：

  1. 尝试水位（last_attempt_*）每次必写 —— 回答"最近一次去抓，抓到了没"
  2. 成功水位（last_success_at / last_period）只有"完整成功"才推进 ——
     没抓到不会伪装成已更新，增量游标也不会跨过缺失的期

用法：
  python selftest.py           # 全部通过退出码 0，否则 1
只用临时库，不触碰 data/citydata.db。
"""
import os
import shutil
import sys
import tempfile
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from ccd import db, freshness                            # noqa: E402
from ccd.models import CityIn, Obs                       # noqa: E402
from ccd.registry import JOB_BY_CODE as JOBS             # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(f"  {'✓' if cond else '✗'} {name}" + (f"   [{detail}]" if detail and not cond else ""))


def state(conn, job):
    return {r["job_code"]: r for r in db.job_status(conn)}[job]


def reset(conn, job):
    conn.execute(
        """UPDATE update_state SET last_success_at=NULL, last_period=NULL,
                  last_attempt_at=NULL, last_attempt_ok=NULL,
                  consecutive_failures=0, note=NULL
           WHERE job_code=?""", (job,))
    conn.commit()


def attempt(conn, job, cities, fails, obs, period=None):
    """模拟一次采集：写库 → 判定 → 记录。返回 (success, missing, reason, written)。"""
    run_id = db.start_run(conn, "selftest", "incremental", job)
    written, _ = db.write_observations(conn, obs, run_id)
    success, missing, reason = db.judge_attempt(cities, fails, written)
    db.finish_run(conn, run_id, "ok" if success else "partial",
                  rows_written=written, message=reason or "")
    db.mark_job(conn, job, run_id, success=success,
                period=(period if success else None), note=reason)
    return success, missing, reason, written


def obs_for(codes, period, metric="housing.new_idx_mom"):
    return [Obs(city_code=c, metric_code=metric, period=period, value=100.1)
            for c in codes]


def main():
    tmp = tempfile.mkdtemp(prefix="ccd_selftest_")
    path = os.path.join(tmp, "t.db")
    conn = db.connect(path)
    db.init_schema(conn)
    db.seed_registry(conn)

    codes = ["110100", "310100", "440100"]
    db.upsert_cities(conn, [
        CityIn(city_code="110100", name="北京", province_name="北京", region="华北"),
        CityIn(city_code="310100", name="上海", province_name="上海", region="华东"),
        CityIn(city_code="440100", name="广州", province_name="广东", region="华南"),
    ])
    JOB = "housing"
    PERIOD = "2026-08"

    print("\n[1] 完整成功：两道水位都应推进")
    reset(conn, JOB)
    ok, miss, reason, w = attempt(conn, JOB, 3, 0, obs_for(codes, PERIOD), PERIOD)
    s = state(conn, JOB)
    check("判定为成功", ok is True)
    check("写入 3 行", w == 3, f"written={w}")
    check("last_success_at 已推进", s["last_success_at"] is not None)
    check("last_period 已推进", s["last_period"] == PERIOD, str(s["last_period"]))
    check("last_attempt_ok = 1", s["last_attempt_ok"] == 1)
    check("连败归零", s["consecutive_failures"] == 0)
    check("note 已清空", not s["note"], str(s["note"]))
    check("未到期（刚成功）", s["is_due"] == 0)

    print("\n[2] 部分城市失败：成功水位必须原地不动")
    before = dict(state(conn, JOB))
    ok, miss, reason, w = attempt(conn, JOB, 3, 1, obs_for(codes[:2], "2026-09"), "2026-09")
    s = state(conn, JOB)
    check("判定为未抓全", ok is False)
    check("missing=1", miss == 1, str(miss))
    check("last_success_at 未推进", s["last_success_at"] == before["last_success_at"])
    check("last_period 未推进（关键：增量游标不跨期）",
          s["last_period"] == PERIOD, str(s["last_period"]))
    check("last_attempt_at 已更新", s["last_attempt_at"] is not None)
    check("last_attempt_ok = 0", s["last_attempt_ok"] == 0)
    check("连败 = 1", s["consecutive_failures"] == 1, str(s["consecutive_failures"]))
    check("retry_pending = 1（不等周期立即重试）", s["retry_pending"] == 1)
    check("is_due = 1（即使 cadence 未到期）", s["is_due"] == 1)
    check("note 记下了原因", "城未成功" in (s["note"] or ""), str(s["note"]))

    print("\n[3] 上游返回 0 行：不能算成功")
    reset(conn, JOB)
    ok, miss, reason, w = attempt(conn, JOB, 3, 0, [], None)
    s = state(conn, JOB)
    check("判定为失败", ok is False)
    check("原因指明未写入", "未写入任何数据" in (reason or ""), str(reason))
    check("成功水位仍为空（首次也没成功）", s["last_success_at"] is None)
    check("尝试水位已写", s["last_attempt_at"] is not None)

    print("\n[4] 全部城市失败：不能算成功")
    reset(conn, JOB)
    ok, miss, reason, w = attempt(conn, JOB, 3, 3, [], None)
    check("判定为失败", ok is False)
    check("missing=3", miss == 3, str(miss))

    print("\n[5] 连败达到上限后停止自动重试（避免结构性缺口无限重跑）")
    reset(conn, JOB)
    attempt(conn, JOB, 3, 0, obs_for(codes, PERIOD), PERIOD)   # 先成功一次
    for _ in range(db.MAX_RETRY):
        attempt(conn, JOB, 3, 1, obs_for(codes[:2], "2026-09"), "2026-09")
    s = state(conn, JOB)
    check(f"连败 = {db.MAX_RETRY}", s["consecutive_failures"] == db.MAX_RETRY,
          str(s["consecutive_failures"]))
    check("retry_pending 归 0", s["retry_pending"] == 0)
    check("停止自动重试", s["is_due"] == 0)

    print("\n[6] 恢复成功：清零并清除失败备注")
    ok, *_ = attempt(conn, JOB, 3, 0, obs_for(codes, "2026-10"), "2026-10")
    s = state(conn, JOB)
    check("判定为成功", ok is True)
    check("连败归零", s["consecutive_failures"] == 0)
    check("last_period 追到 2026-10", s["last_period"] == "2026-10", str(s["last_period"]))
    check("note 清空", not s["note"], str(s["note"]))

    print("\n[7] 超期告警：未成功时长 > 1.5 × 周期 时 is_stale = 1")
    conn.execute("UPDATE update_state SET last_success_at=datetime('now','localtime','-60 day') "
                 "WHERE job_code=?", (JOB,))
    conn.commit()
    s = state(conn, JOB)
    check("is_stale = 1（monthly 60 天 > 45 天）", s["is_stale"] == 1, str(s["is_stale"]))
    check("is_due = 1", s["is_due"] == 1)
    conn.execute("UPDATE update_state SET last_success_at=datetime('now','localtime','-20 day') "
                 "WHERE job_code=?", (JOB,))
    conn.commit()
    check("未超期时 is_stale = 0", state(conn, JOB)["is_stale"] == 0)

    print("\n[8] 旧库迁移：补回尝试水位列、清掉已废弃的明细列")
    # WAL 模式下未 checkpoint 的数据还在 -wal 里，直接 copy 主库文件会丢表
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    old = os.path.join(tmp, "old.db")
    shutil.copy(path, old)
    c2 = db.connect(old)
    # 造一个"上一版库"：视图先删（列被视图引用时无法 DROP），
    # 再删掉尝试水位两列、加回后来被判定为冗余的两个明细列
    for v in ("v_job_due", "v_metric_latest", "v_metric_health", "v_dataset_health"):
        c2.execute(f"DROP VIEW IF EXISTS {v}")
    for col in ("last_attempt_at", "last_attempt_ok"):
        c2.execute(f"ALTER TABLE update_state DROP COLUMN {col}")
    for col in ("last_attempt_rows", "last_attempt_missing"):
        c2.execute(f"ALTER TABLE update_state ADD COLUMN {col} INTEGER")
    c2.commit()
    added, dropped = db.init_schema(c2)       # 重建视图 → 补列 → 清废弃列 → 回填历史
    check("补回 2 列尝试水位", len(added) == 2, str(added))
    check("清掉 2 个废弃明细列", len(dropped) == 2, str(dropped))
    cols = [r[1] for r in c2.execute("PRAGMA table_info(update_state)")]
    check("废弃列已不在表中",
          "last_attempt_rows" not in cols and "last_attempt_missing" not in cols, str(cols))
    check("重复迁移幂等", db.migrate(c2) == ([], []), str(db.migrate(c2)))
    s = {r["job_code"]: r for r in db.job_status(c2)}[JOB]
    check("历史回填后 attempt 水位非空", s["last_attempt_at"] is not None)
    check("回填后不误判为到期", s["is_due"] == 0, str(s["is_due"]))
    c2.close()

    print("\n[9] 全新库：没跑过第一轮不算超期，但应当到期")
    fresh = os.path.join(tmp, "fresh.db")
    c3 = db.connect(fresh)
    db.init_schema(c3)
    db.seed_registry(c3)
    rows = {r["job_code"]: r for r in db.job_status(c3)}
    check("全部到期（新装）", all(r["is_due"] == 1 for r in rows.values()))
    check("无一超期（避免满屏误报）", all(r["is_stale"] == 0 for r in rows.values()),
          str({k: v["is_stale"] for k, v in rows.items() if v["is_stale"]}))
    c3.close()

    print("\n[10] 期号新鲜度：看数据所属期，不看抓取时间")
    today = date(2026, 10, 17)
    v, lag, _ = freshness.judge("2026-09", freshness.KIND_MONTH, today)
    check("月度：期号追到上月 → fresh（本轮可跳过抓取）", v == "fresh", v)
    v, lag, _ = freshness.judge("2026-08", freshness.KIND_MONTH, today)
    check("月度：只到两月前 → stale（需抓）", v == "stale", f"{v} lag={lag}")
    v, _, _ = freshness.judge("2026-12", freshness.KIND_MONTH, today)
    check("月度：期号超前 → 仍 fresh（不会因超前误抓）", v == "fresh", v)
    v, lag, _ = freshness.judge(f"R12M:{today}", freshness.KIND_WINDOW_END, today, grace=7)
    check("滚动窗口：末端为今天 → fresh", v == "fresh", f"{v} lag={lag}")
    v, lag, _ = freshness.judge(f"R12M:{today - timedelta(days=8)}",
                                freshness.KIND_WINDOW_END, today, grace=7)
    check("滚动窗口：末端落后 8 天 > 容忍 7 天 → stale", v == "stale", f"{v} lag={lag}")
    v, _, _ = freshness.judge("CLIM:2016-2025-12", freshness.KIND_YEAR, today)
    check("年度：追到上一年 2025 → fresh", v == "fresh", v)
    v, _, _ = freshness.judge("CLIM:2016-2024-12", freshness.KIND_YEAR, today)
    check("年度：只到 2024 → stale", v == "stale", v)
    v, _, _ = freshness.judge("SNAP:2026-10-16", "", today)
    check("未声明 period_kind → unknown（不判、照常抓）", v == "unknown", v)
    v, _, _ = freshness.judge(None, freshness.KIND_MONTH, today)
    check("期号为空 → unknown", v == "unknown", v)

    print("\n[11] 守卫：期号自指或不可预测的数据集必须关掉期号判定")
    check("poi 不启用（period 是写库日期，判它会永远新鲜）",
          JOBS["poi"].period_kind == "", JOBS["poi"].period_kind)
    for code in ("admin", "cost", "proximity"):
        check(f"{code} 不启用期号判定", JOBS[code].period_kind == "",
              JOBS[code].period_kind)
    for code in ("housing", "air", "climate"):
        check(f"{code} 启用期号判定", bool(JOBS[code].period_kind),
              JOBS[code].period_kind)

    print("\n[12] 城市能级：官方 337 城分级不被悄悄改坏")
    from ccd import tiers                                # noqa: E402
    sizes = dict(tiers.counts())
    expect = {"一线": 4, "新一线": 15, "二线": 30, "三线": 70, "四线": 90, "五线": 128}
    check("各线规模与官方一致（4/15/30/70/90/128）", sizes == expect, str(sizes))
    check("合计 337 城", sum(sizes.values()) == 337, str(sum(sizes.values())))
    check("短名无跨级重复", len(tiers.TIER_OF) == 337, str(len(tiers.TIER_OF)))
    # 归一化只剥通用行政后缀：民族限定语必须保留，否则自治州一个都对不上
    check("自治州保留民族限定语",
          tiers.norm("恩施土家族苗族自治州") == "恩施土家族苗族",
          tiers.norm("恩施土家族苗族自治州"))
    check("地区/盟/市 正常剥离",
          (tiers.norm("喀什地区"), tiers.norm("兴安盟"), tiers.norm("苏州市")) ==
          ("喀什", "兴安", "苏州"))
    # 抽几个已知锚点，防止名单被整体平移
    check("一线四城正确",
          all(tiers.tier_of(c) == "一线" for c in ("北京", "上海", "深圳", "广州")))
    check("青岛/天津属新一线（曾被手写成二线）",
          (tiers.tier_of("青岛"), tiers.tier_of("天津")) == ("新一线", "新一线"))
    check("排名跨级连续：郑州 13 / 洛阳 48 / 开封 123",
          (tiers.rank_of("郑州"), tiers.rank_of("洛阳"), tiers.rank_of("开封")) == (13, 48, 123),
          f"{tiers.rank_of('郑州')}/{tiers.rank_of('洛阳')}/{tiers.rank_of('开封')}")
    check("未收录返回空串，不猜", tiers.tier_of("不存在市") == "")

    conn.close()
    shutil.rmtree(tmp, ignore_errors=True)

    # ---------------------------------------------------------------- 13
    print("\n[13] 消费支出八大类：完整性硬校验拦住残缺数据")
    # 这是「宁愿少也不要错」的落地点：只披露 4 类的城市若被当成完整数据，
    # 算出来的占比全是错的，而错的结构比没有结构更糟。
    import import_spend as S13

    # 全体居民口径的记录，source_ref 必须写明口径（见 import_spend.caliber_declared）
    CAL = {"source_ref": "测试用：全体居民口径（selftest 夹具）"}

    full = {"total": 1000, "items": {k: 125 for k, _ in S13.ITEMS}, **CAL}
    ok, why, ratio = S13.check(full)
    check("八类齐全且合计吻合 → 通过", ok and abs(ratio - 1.0) < 1e-9, why)

    part = {"total": 1000, "items": {"food": 200, "housing": 300}}
    ok2, why2, _ = S13.check(part)
    check("只给 2 类 → 拒绝，且说明缺哪几类", (not ok2) and "缺 6 类" in why2, why2)

    # 和 = 300 + 7×100 = 1000，比总支出 800 高 25%
    off = {"total": 800, "items": {**{k: 100 for k, _ in S13.ITEMS}, "food": 300}, **CAL}
    ok3, why3, _ = S13.check(off)
    check("分项和超总支出 25% → 拒绝", (not ok3) and "超出" in why3, why3)

    # 和 = 119 + 7×100 = 819，比总支出 810 高 1.1%，落在放行区间
    tiny = {"total": 810, "items": {**{k: 100 for k, _ in S13.ITEMS}, "food": 119}, **CAL}
    ok4, _, r4 = S13.check(tiny)
    check("四舍五入造成的 2% 内偏差 → 放行", ok4 and 1.0 < r4 <= 1.02, f"{r4:.3f}")

    check("缺总支出 → 拒绝", not S13.check({"items": {}})[0])
    check("八大类序号固定为官方次序",
          [k for k, _ in S13.ITEMS] == ["food", "clothing", "housing", "household",
                                        "transport", "edu_culture", "health", "other"])

    # 口径事故：有的市只发布城镇/农村两套口径（随州即是），没有全体居民口径。
    # 若把农村那套误填进全体居民列，两道恒等式（八项和=总额、收入四项和=可支配收入）
    # 照样成立，常规校验抓不住 —— 只能靠「source_ref 必须声明口径」这条硬规则拦下。
    rural = {"total": 1000, "items": {k: 125 for k, _ in S13.ITEMS},
             "source_ref": "测试用：农村居民人均收支情况（误填为全体口径）"}
    ok5, why5, _ = S13.check(rural)
    check("农村口径误填进全体居民列 → 拒绝（口径未声明）",
          (not ok5) and "口径声明缺失" in why5, why5)

    # ---------------------------------------------------------------- 14
    print("\n[14] 逐城资料档案：状态机与 OCR 表格解析")
    # 档案是「每城查到哪一步」的唯一记录。它一旦失真，后续所有补数都会在
    # 错误的起点上重做——所以状态合法性、verified 的完备性必须被断言。
    import json as _json
    import os as _os
    import sqlite3

    from atlas import CITIES as A_CITIES, STATUSES, all_profiles
    from atlas import STANDARD_PATHS, PATH_STATES, default_paths, exhaustive
    from tools.ocr_table import assign, group_rows

    # 一致性核对 + 双口径事故模拟都在**真实库的临时副本**上跑。
    # 2026-11-28 修复：此前这里直连真实库，而下方 put(conn,"110100","2024-12",...)
    # 用 INSERT OR REPLACE 覆盖真实北京城镇行（source_ref 改成 'selftest'），
    # 末尾 DELETE ... WHERE source_ref='selftest' 把真实数据一起删掉 —— 每次自检
    # 都静默抹掉一座刚补录的城市。用副本后真实库绝不被写。
    import shutil as _shutil, tempfile as _tempfile
    _real_db = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "data", "citydata.db")
    _tmp_dir = _tempfile.mkdtemp(prefix="selftest14_")
    _copy_db = os.path.join(_tmp_dir, "citydata.db")
    _shutil.copy2(_real_db, _copy_db)
    conn = sqlite3.connect(_copy_db)
    n_city = conn.execute("SELECT COUNT(*) FROM city WHERE is_active=1").fetchone()[0]
    profs = all_profiles()
    check("每座城市都有档案", len(profs) == n_city, f"档案 {len(profs)} / 城市 {n_city}")

    bad_status = [p["city"] for p in profs if p["status"] not in STATUSES]
    check("档案状态都在状态机内", not bad_status, str(bad_status[:5]))

    # verified 必须真的有数：缺任一类的 verified 会让「已收录 N 城」撒谎
    hollow = []
    for p in profs:
        if p["status"] != "verified":
            continue
        items = p.get("items") or {}
        if not p.get("total") or any(items.get(k) is None for k, _ in S13.ITEMS):
            hollow.append(p["city"])
    check("verified 档案必须有总支出 + 完整八类", not hollow, str(hollow[:5]))

    # verified 也必须过完整性校验，口径与入库完全一致
    off_ratio = []
    for p in profs:
        if p["status"] != "verified":
            continue
        items = p.get("items") or {}
        total = p.get("total") or 0
        s = sum(v for v in items.values() if v is not None)
        if total and not (S13.TOL[0] <= s / total <= S13.TOL[1]):
            off_ratio.append(f"{p['city']} {s}/{total}")
    check("verified 档案的八项和都在 ±2% 内", not off_ratio, str(off_ratio[:5]))

    # OCR 行聚类：同一行的多个单元格（y 抖动 0.006）必须并成一行
    blocks = [{"x": 0.01, "y": 0.500, "w": 0.05, "h": 0.02, "conf": .9, "t": "济南市"},
              {"x": 0.30, "y": 0.506, "w": 0.04, "h": 0.02, "conf": .9, "t": "32922"},
              {"x": 0.50, "y": 0.535, "w": 0.04, "h": 0.02, "conf": .9, "t": "8093"}]
    rows = group_rows(blocks)
    check("OCR 行聚类把同一行并起来（0.006 抖动）", len(rows) == 2, f"{len(rows)} 行")

    anchors = {"消费支出": 0.32, "食品烟酒": 0.52}
    got = assign(rows[0], anchors)
    check("OCR 列分配按最近锚点落位",
          got.get("消费支出") == 32922 and got.get("食品烟酒") is None, str(got))

    # 同一列出现两个数时不能静默取一个，必须标冲突
    conflict = assign([{"x": 0.32, "y": 0.5, "w": 0.04, "h": 0.02, "conf": .9, "t": "100"},
                       {"x": 0.33, "y": 0.5, "w": 0.04, "h": 0.02, "conf": .9, "t": "200"}],
                      {"消费支出": 0.32})
    check("同列两个数 → 标冲突而不是随便取一个",
          isinstance(conflict.get("消费支出"), tuple), str(conflict))

    # ---------------------------------------------------------------- 15
    print("\n[15] 查证路径清单：「没找到」不等于「不存在」")
    # 判 no_public_data 太早，会把还有年鉴/调查队可挖的城市永久判死，
    # 而且下次不会再查。所以「穷尽」必须是程序判据，不能靠记忆。
    fresh = {"paths": default_paths()}
    ok, left = exhaustive(fresh)
    check("新档案一定不算穷尽", (not ok) and len(left) == 5, f"剩 {len(left)} 条")

    done = {"paths": default_paths()}
    for mid in [p["id"] for p in STANDARD_PATHS]:
        done["paths"][mid]["state"] = "tried_empty"
    ok, left = exhaustive(done)
    check("市级路径全试过才算穷尽（省级可选不阻塞）", ok and not left, str(left))

    # 省级那条不该阻塞判定：省年鉴给不给八类，跟这座城市自己不发布无关
    prov = {"paths": default_paths()}
    for m in STANDARD_PATHS:
        if m["level"] == "city":
            prov["paths"][m["id"]]["state"] = "tried_empty"
    ok, _ = exhaustive(prov)
    check("省级路径留 todo 不阻塞穷尽判定", ok)

    # 老档案没有 paths 字段，读时要能补全，否则 337 份历史档案全部报错
    from atlas import ensure_paths
    legacy = ensure_paths({"city": "x"})
    check("老档案缺 paths 字段时自动补全",
          set(legacy["paths"]) == {p["id"] for p in STANDARD_PATHS},
          str(list(legacy["paths"])[:3]))

    bad_state = [p["city"] for p in profs
                 if any(v.get("state") not in PATH_STATES
                        for v in ensure_paths(p)["paths"].values())]
    check("档案里的路径状态都在合法取值内", not bad_state, str(bad_state[:5]))

    # 已判官方不发布的城市，必须留下 blockers 说明到底卡在哪
    no_data = [p for p in profs if p["status"] == "no_public_data"]
    mute = [p["city"] for p in no_data if not (p.get("blockers") or [])]
    check("no_public_data 必须写明 blockers", not mute, str(mute[:5]))

    print("\n[16] 双口径（全体居民 / 城镇常住居民）不许混排")
    # 2026-10-18 用户拍板「双口径并列」。这条组守的是：两套口径在**数据层**就分开，
    # 而不是靠展示层自律 —— 只要 metric_code 不共用，任何按 spend.% 的排行都纳不进城镇行。
    from ccd import registry
    all_codes = {m.metric_code for m in registry.METRICS}
    all_spend = {c for c in all_codes if c.startswith("spend.")}
    urban_spend = {c for c in all_codes if c.startswith("spend_urban.")}
    check("两套口径各登记 9 项（总支出 + 八大类）",
          len(all_spend) == 9 and len(urban_spend) == 9,
          f"全体 {len(all_spend)} / 城镇 {len(urban_spend)}")
    check("两套口径 metric_code 无交集（前缀靠 '.' 截断，不会互相命中）",
          not (all_spend & urban_spend), str(sorted(all_spend & urban_spend)[:3]))
    # LIKE 'spend.%' 必须命中不到 spend_urban.*，否则库层还是会混
    check("SQL 前缀 spend.% 命中不到 spend_urban.%",
          not any(c.startswith("spend.") for c in urban_spend))

    from import_spend import metric_prefix, check as spend_check
    check("caliber=all 落到 spend.*", metric_prefix({}) == "spend")
    check("caliber=urban 落到 spend_urban.*", metric_prefix({"caliber": "urban"}) == "spend_urban")
    # 口径写错必须炸，不能静默当成全体居民 —— 这条是防人手的，比防代码重要
    try:
        metric_prefix({"caliber": "城乡合计"})
        raised = False
    except ValueError:
        raised = True
    check("未知口径直接抛错，不静默归入全体居民", raised)

    # 城镇数据不得同时写进全体居民列：这是双口径最容易出的事故。
    # 用临时库造数据测，不能只看真库有没有反例（真库没反例可能只是还没人写错）。
    from import_spend import ITEMS as SPEND_ITEMS
    ITEM_KEYS = [k for k, _ in SPEND_ITEMS]

    def urban_leak(c):
        """同城同期两套口径并存是合法的 —— 无锡、江苏全省年鉴都同时发布全体居民与城镇两套。
        真正的事故是城镇数据被抄进全体居民列，表现为两套 total 数值相同。"""
        return c.execute(
            """SELECT a.city_code FROM city_metric a JOIN city_metric b
                 ON a.city_code=b.city_code AND a.period=b.period
               WHERE a.metric_code='spend_urban.total' AND b.metric_code='spend.total'
                 AND a.value IS NOT NULL AND b.value IS NOT NULL
                 AND ABS(a.value - b.value) < 0.005""").fetchall()

    def urban_worst(c):
        worst = 0.0
        for code, period, total in c.execute(
                """SELECT city_code, period, value FROM city_metric
                   WHERE metric_code='spend_urban.total' AND value IS NOT NULL""").fetchall():
            s = c.execute(
                """SELECT SUM(value) FROM city_metric
                   WHERE city_code=? AND period=? AND metric_code LIKE 'spend_urban.%'
                     AND metric_code<>'spend_urban.total' AND value IS NOT NULL""",
                (code, period)).fetchone()[0] or 0.0
            worst = max(worst, abs(s / total - 1))
        return worst

    def put(c, code, period, total, items):
        now = db.now()
        c.execute("""INSERT OR REPLACE INTO city_metric
                       (city_code, metric_code, period, value, confidence,
                        source_id, source_ref, collected_at)
                     VALUES (?,?,?,?,?,?,?,?)""",
                  (code, "spend_urban.total", period, total, "high",
                   "stats_yearbook", "selftest", now))
        for i, v in enumerate(items):
            c.execute("""INSERT OR REPLACE INTO city_metric
                           (city_code, metric_code, period, value, confidence,
                            source_id, source_ref, collected_at)
                         VALUES (?,?,?,?,?,?,?,?)""",
                      (code, f"spend_urban.{ITEM_KEYS[i]}", period, v, "high",
                       "stats_yearbook", "selftest", now))
        c.commit()

    put(conn, "110100", "2024-12", 41200.0,
        [11000.0, 2700.0, 10000.0, 2300.0, 5500.0, 5400.0, 3300.0, 1000.0])
    w = urban_worst(conn)
    check("城镇口径完整的行，八项和偏差在 2% 内被判通过", w <= 0.02, f"{w:.3%}")
    check("城镇口径好的行不触发串口径告警", not urban_leak(conn))

    # 故意把总支出改大到差 5%，校验必须抓到 —— 否则库里会出现自相矛盾的城镇行
    conn.execute("UPDATE city_metric SET value=43300 WHERE city_code='110100' "
                 "AND metric_code='spend_urban.total' AND period='2024-12'")
    conn.commit()
    w2 = urban_worst(conn)
    check("城镇口径总支出被改错 5% 时校验能抓到", w2 > 0.02, f"{w2:.3%}")

    # 同一城同期再塞一份全体居民总数 —— 两套口径并存是合法的，不该报警
    conn.execute("""INSERT OR REPLACE INTO city_metric
                      (city_code, metric_code, period, value, confidence,
                       source_id, source_ref, collected_at)
                    VALUES ('110100','spend.total','2024-12',50667,'high',
                            'stats_bulletin','selftest',?)""", (db.now(),))
    conn.commit()
    check("同城同期两套口径并存（数值不同）不报警", not urban_leak(conn))

    # 真事故：把城镇值抄进全体居民列，两套 total 数值相同。此时必须报出来
    conn.execute("UPDATE city_metric SET value=43300 WHERE city_code='110100' "
                 "AND metric_code='spend.total' AND period='2024-12'")
    conn.commit()
    check("城镇值被抄进全体居民列（两套 total 相同）时报警", bool(urban_leak(conn)))

    conn.execute("DELETE FROM city_metric WHERE source_ref='selftest'")
    conn.commit()
    conn.close()
    _shutil.rmtree(_tmp_dir, ignore_errors=True)   # 临时副本用完即删，真实库全程只读

    print("\n" + "=" * 60)
    print(f"通过 {len(PASS)} · 失败 {len(FAIL)}")
    if FAIL:
        print("失败项：" + "; ".join(FAIL))
        return 1
    print("全部通过：没抓到不会被当成已更新。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
