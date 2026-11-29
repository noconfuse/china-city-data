# -*- coding: utf-8 -*-
"""
存储层。

面向"数据服务"的五个保证：
  1. 幂等 —— 同一 (city, metric, period) 重复写入结果一致
  2. 留痕 —— 值发生变化时自动写入 city_metric_rev，可对账
  3. 血缘 —— 每行都带 source_id / source_ref / collected_at / confidence
  4. 可调度 —— update_state 维护每个数据集的游标与到期判断
  5. 不伪装 —— "没抓到"与"已更新"在调度层严格区分：尝试水位每次必写，
     成功水位仅在完整成功时推进。数据旧不可怕，怕的是旧了而你不知道。
"""
import csv
import os
import sqlite3
from datetime import datetime

from . import config
from .models import CityIn, Obs
from .registry import METRIC_BY_CODE, METRICS, SOURCES

SCHEMA = None


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ---------------------------------------------------------------------------
# 连接与建表
# ---------------------------------------------------------------------------
def connect(path=None):
    path = path or config.DB_PATH
    config.ensure_dirs()
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA synchronous = NORMAL")
    return conn


def init_schema(conn):
    global SCHEMA
    if SCHEMA is None:
        with open(config.SCHEMA_PATH, encoding="utf-8") as f:
            SCHEMA = f.read()
    conn.executescript(SCHEMA)
    # CREATE TABLE IF NOT EXISTS 不会修改已存在的表，缺列必须显式补。
    # 视图先于补列创建是安全的：SQLite 视图惰性解析列引用，补列后即可查询。
    added, dropped = migrate(conn)
    conn.commit()
    return added, dropped


# ---------------------------------------------------------------------------
# 结构迁移（旧库兼容）
# ---------------------------------------------------------------------------
MIGRATIONS = [
    ("update_state", "last_attempt_at", "TEXT"),
    ("update_state", "last_attempt_ok", "INTEGER"),
]

# 曾经加过、后被判定为冗余的列。明细本来就存在 ingest_run，
# 调度层只保留"最近一次尝试成没成"这一个信号即可。
DROPPED = [
    ("update_state", "last_attempt_rows"),
    ("update_state", "last_attempt_missing"),
]

# 旧库补列后尝试水位为空，会被 is_due 判成"从未尝试 → 立即重跑"。
# 把历史上那次成功当成"最近一次尝试也是成功的"，避免升级后触发一次无谓的全量重采。
BACKFILLS = [
    """UPDATE update_state
          SET last_attempt_at = last_success_at, last_attempt_ok = 1
        WHERE last_attempt_at IS NULL AND last_success_at IS NOT NULL""",
]


def migrate(conn):
    """补齐旧库缺失的列、清掉已废弃的列并回填历史。幂等。

    返回 (added, dropped) 两个列表，便于迁移时打印实际动作。
    """
    added, dropped = [], []
    for table, col, typ in MIGRATIONS:
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if col not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
            added.append(f"{table}.{col}")
    # DROP COLUMN 需 SQLite >= 3.35；且此时 v_job_due 已由 schema 重建为不引用旧列，
    # 否则 SQLite 会拒绝删除被视图引用的列。
    for table, col in DROPPED:
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if col in cols:
            try:
                conn.execute(f"ALTER TABLE {table} DROP COLUMN {col}")
                dropped.append(f"{table}.{col}")
            except Exception:                     # noqa: BLE001
                pass                              # 老版本 SQLite 不支持则保留，不影响功能
    for sql in BACKFILLS:
        conn.execute(sql)
    conn.commit()
    return added, dropped


def seed_registry(conn, verbose=False):
    """把数据源与指标字典写入数据库（幂等）。"""
    conn.executemany(
        """INSERT INTO source (source_id,name,homepage,provider,license,commercial_use,
                               attribution,update_cadence,risk_note)
           VALUES (:source_id,:name,:homepage,:provider,:license,:commercial_use,
                   :attribution,:update_cadence,:risk_note)
           ON CONFLICT(source_id) DO UPDATE SET
             name=excluded.name, homepage=excluded.homepage, provider=excluded.provider,
             license=excluded.license, commercial_use=excluded.commercial_use,
             attribution=excluded.attribution, update_cadence=excluded.update_cadence,
             risk_note=excluded.risk_note""",
        [s.__dict__ for s in SOURCES],
    )
    conn.executemany(
        """INSERT INTO metric (metric_code,name_zh,name_en,category,unit,currency,direction,
                               cadence,aggregation,decimals,source_id,description)
           VALUES (:metric_code,:name_zh,:name_en,:category,:unit,:currency,:direction,
                   :cadence,:aggregation,:decimals,:source_id,:description)
           ON CONFLICT(metric_code) DO UPDATE SET
             name_zh=excluded.name_zh, name_en=excluded.name_en, category=excluded.category,
             unit=excluded.unit, currency=excluded.currency, direction=excluded.direction,
             cadence=excluded.cadence, aggregation=excluded.aggregation,
             decimals=excluded.decimals, source_id=excluded.source_id,
             description=excluded.description""",
        [m.__dict__ for m in METRICS],
    )
    # 任务状态表初始化（不覆盖已有游标）
    from .registry import JOBS
    conn.executemany(
        """INSERT INTO update_state (job_code, cadence) VALUES (?,?)
           ON CONFLICT(job_code) DO UPDATE SET cadence=excluded.cadence""",
        [(j.code, j.cadence) for j in JOBS],
    )
    conn.commit()
    if verbose:
        print(f"  指标字典 {len(METRICS)} 条 · 数据源 {len(SOURCES)} 条 · 任务 {len(JOBS)} 个")


# ---------------------------------------------------------------------------
# 城市维表
# ---------------------------------------------------------------------------
def upsert_cities(conn, cities):
    rows = [{
        "city_code": c.city_code, "name": c.name,
        "full_name": getattr(c, "full_name", None),
        "province_code": getattr(c, "province_code", None),
        "province_name": c.province_name, "region": c.region, "tier": c.tier,
        "lat": c.lat, "lon": c.lon, "geo_source": getattr(c, "geo_source", None),
        "osm_name": c.osm_name, "osm_admin_level": c.osm_admin_level,
        "is_municipality": getattr(c, "is_municipality", 0),
        "updated_at": now(),
    } for c in cities]
    conn.executemany(
        """INSERT INTO city (city_code,name,full_name,province_code,province_name,region,
                             tier,lat,lon,geo_source,osm_name,osm_admin_level,
                             is_municipality,updated_at)
           VALUES (:city_code,:name,:full_name,:province_code,:province_name,:region,
                   :tier,:lat,:lon,:geo_source,:osm_name,:osm_admin_level,
                   :is_municipality,:updated_at)
           ON CONFLICT(city_code) DO UPDATE SET
             name=excluded.name, full_name=excluded.full_name,
             province_code=excluded.province_code, province_name=excluded.province_name,
             region=excluded.region, tier=excluded.tier, lat=excluded.lat, lon=excluded.lon,
             geo_source=excluded.geo_source, osm_name=excluded.osm_name,
             osm_admin_level=excluded.osm_admin_level,
             is_municipality=excluded.is_municipality, updated_at=excluded.updated_at""",
        rows,
    )
    conn.commit()
    return len(rows)


def upsert_aliases(conn, aliases):
    """aliases: list of (alias, alias_type, city_code)"""
    conn.executemany(
        """INSERT INTO city_alias (alias, alias_type, city_code) VALUES (?,?,?)
           ON CONFLICT(alias, alias_type) DO UPDATE SET city_code=excluded.city_code""",
        aliases,
    )
    conn.commit()
    return len(aliases)


def load_cities(conn, require_geo=False, require_osm=False):
    sql = "SELECT * FROM city WHERE is_active=1"
    if require_geo:
        sql += " AND lat IS NOT NULL AND lon IS NOT NULL"
    if require_osm:
        sql += " AND osm_name IS NOT NULL"
    sql += " ORDER BY city_code"
    return [CityIn(
        city_code=r["city_code"], name=r["name"], lat=r["lat"], lon=r["lon"],
        osm_name=r["osm_name"], osm_admin_level=r["osm_admin_level"],
        province_name=r["province_name"], region=r["region"], tier=r["tier"],
    ) for r in conn.execute(sql)]


# ---------------------------------------------------------------------------
# 采集运行
# ---------------------------------------------------------------------------
def start_run(conn, script, mode, job_code=None, args=""):
    cur = conn.execute(
        """INSERT INTO ingest_run (script,mode,job_code,args,started_at,status)
           VALUES (?,?,?,?,?,'running')""",
        (script, mode, job_code, args, now()),
    )
    conn.commit()
    return cur.lastrowid


def finish_run(conn, run_id, status, items_ok=0, items_failed=0,
               rows_written=0, rows_skipped=0, message=""):
    conn.execute(
        """UPDATE ingest_run SET finished_at=?, status=?, items_ok=?, items_failed=?,
                                 rows_written=?, rows_skipped=?, message=?
           WHERE run_id=?""",
        (now(), status, items_ok, items_failed, rows_written, rows_skipped,
         message[:500], run_id),
    )
    conn.commit()


# ---------------------------------------------------------------------------
# 事实写入
# ---------------------------------------------------------------------------
def write_observations(conn, obs, run_id=None):
    """批量写入观测值。返回 (写入数, 跳过数)。

    跳过规则：value 与 value_text 均为空 —— 宁缺勿滥，不用 None 覆盖已有值。
    """
    rows, skipped = [], 0
    ts = now()
    for o in obs:
        if o.value is None and not o.value_text:
            skipped += 1
            continue
        m = METRIC_BY_CODE.get(o.metric_code)
        if m is None:
            raise KeyError(f"指标未登记: {o.metric_code}（请先加入 ccd/registry.py）")
        rows.append({
            "city_code": o.city_code, "metric_code": o.metric_code, "period": o.period,
            "value": o.value, "value_text": o.value_text,
            "unit": o.unit or m.unit, "confidence": o.confidence,
            "source_id": m.source_id, "source_ref": o.source_ref,
            "is_public": m.is_public, "run_id": run_id, "collected_at": ts,
        })
    if not rows:
        return 0, skipped
    conn.executemany(
        """INSERT INTO city_metric (city_code,metric_code,period,value,value_text,unit,
                                    confidence,source_id,source_ref,is_public,run_id,collected_at)
           VALUES (:city_code,:metric_code,:period,:value,:value_text,:unit,
                   :confidence,:source_id,:source_ref,:is_public,:run_id,:collected_at)
           ON CONFLICT(city_code,metric_code,period) DO UPDATE SET
             value=excluded.value, value_text=excluded.value_text, unit=excluded.unit,
             confidence=excluded.confidence, source_id=excluded.source_id,
             source_ref=excluded.source_ref, is_public=excluded.is_public,
             run_id=excluded.run_id, collected_at=excluded.collected_at""",
        rows,
    )
    conn.commit()
    return len(rows), skipped


# 连续未成功达到该次数后停止自动重试，退回按周期调度（避免结构性缺口无限重跑）
# 注：与 schema.sql 中 v_job_due 的重试上限必须一致
MAX_RETRY = 5


def judge_attempt(n_cities, n_failed, rows_written):
    """判定一次采集是否算"完整成功"。

    这是"没抓到就不更新"的判据落点——写入层不覆盖旧值，调度层不推进水位。
    只要不满足完整成功，last_success_at / last_period 都不动，
    于是缺的数据会在下一轮被自动重试，而不是被静默地当成"已更新"。

    返回 (success, missing, reason)。
    """
    missing = max(int(n_failed or 0), 0)
    if rows_written <= 0:
        return False, missing, "本次未写入任何数据（上游无数据或全部被跳过）"
    if n_cities and missing >= n_cities:
        return False, missing, f"{missing}/{n_cities} 城全部未成功"
    if missing:
        return False, missing, f"{missing}/{n_cities} 城未成功 · 游标不推进，下轮自动补齐"
    return True, 0, None


def mark_job(conn, job_code, run_id, *, success, period=None, note=None):
    """记录一次采集尝试。两套水位语义见 update_state 表注释。

    * last_attempt_at / last_attempt_ok 每次必写 —— 回答"最近一次去抓，抓到了没"
    * last_success_at / last_period 仅 success=True 时推进 ——
      "没抓到"不会伪装成"已更新"，增量游标也不会跨过缺失的期

    本次写了多少行、哪几个城失败，明细在 ingest_run 里，不在这里重复存。
    """
    ts = now()
    if success:
        conn.execute(
            """UPDATE update_state
               SET last_success_at=?, last_period=?, last_run_id=?,
                   last_attempt_at=?, last_attempt_ok=1,
                   consecutive_failures=0, note=?
               WHERE job_code=?""",
            (ts, period, run_id, ts, note, job_code),
        )
    else:
        conn.execute(
            """UPDATE update_state
               SET last_run_id=?, last_attempt_at=?, last_attempt_ok=0,
                   consecutive_failures=COALESCE(consecutive_failures,0)+1,
                   note=?
               WHERE job_code=?""",
            (run_id, ts, note, job_code),
        )
    conn.commit()


# ---------------------------------------------------------------------------
# 调度查询
# ---------------------------------------------------------------------------
def due_jobs(conn):
    """返回到期需要更新的数据集。"""
    return [dict(r) for r in conn.execute("SELECT * FROM v_job_due ORDER BY job_code")]


def job_status(conn):
    return [dict(r) for r in conn.execute(
        """SELECT job_code,cadence,last_success_at,last_attempt_at,last_attempt_ok,
                  last_period,days_since_success,days_since_attempt,cadence_days,
                  retry_pending,is_due,is_stale,consecutive_failures,note
           FROM v_job_due ORDER BY is_stale DESC, is_due DESC, job_code""")]


def metric_health(conn):
    """指标级健康度（细粒度）。"""
    return [dict(r) for r in conn.execute(
        "SELECT * FROM v_metric_health ORDER BY category, metric_code")]


def dataset_health(conn):
    """数据集级健康度：判断某个数据集能否对外交付。"""
    return [dict(r) for r in conn.execute(
        "SELECT * FROM v_dataset_health ORDER BY category")]


# ---------------------------------------------------------------------------
# 导出
# ---------------------------------------------------------------------------
def export_wide(conn, path, categories=None):
    """导出宽表 CSV（城市 × 指标最新期），供分析或对外交付。"""
    metrics = [m for m in METRICS if (not categories or m.category in categories)]
    codes = [m.metric_code for m in metrics]
    head = ["city_code", "city_name", "province_name", "region", "tier"] + codes

    rows = {r["city_code"]: {"city_code": r["city_code"], "city_name": r["name"],
                             "province_name": r["province_name"], "region": r["region"],
                             "tier": r["tier"]}
            for r in conn.execute("SELECT * FROM city WHERE is_active=1")}
    for r in conn.execute(
        """SELECT city_code, metric_code, value FROM v_metric_latest
           WHERE metric_code IN (%s)""" % ",".join("?" * len(codes)),
        codes,
    ):
        if r["city_code"] in rows:
            rows[r["city_code"]][r["metric_code"]] = r["value"]

    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=head)
        w.writeheader()
        for c in sorted(rows.values(), key=lambda x: x["city_code"]):
            w.writerow({k: c.get(k) for k in head})
    return len(rows), len(codes), path
