-- ============================================================================
-- 中国城市数据服务 · SQLite 数据模型
-- ----------------------------------------------------------------------------
-- 设计原则（面向"数据服务方"而非"报表"）：
--   1. 维度与事实分离：city / metric / source 三个维表 + city_metric 事实长表
--   2. 长表而非宽表：新增维度不需要改表结构，API 可按 metric_code 过滤输出
--   3. 血缘可追溯：每一行数据都能回答"从哪来、什么口径、什么时候采的"
--   4. 版本可回溯：更新覆盖时自动留痕（city_metric_rev），便于 B 端对账
--   5. 质量可量化：confidence 字段区分实测值 / 推算值 / 存疑值
--   6. 增量可编排：update_state 记录每个数据集的游标与到期时间
-- ============================================================================

PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

-- ---------------------------------------------------------------------------
-- 1. 数据源登记（血缘的根）
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS source (
    source_id       TEXT PRIMARY KEY,          -- 内部代号，如 stats70_house
    name            TEXT NOT NULL,             -- 显示名
    homepage        TEXT,
    provider        TEXT,                      -- 提供方
    license         TEXT,                      -- 许可类型
    commercial_use  TEXT NOT NULL DEFAULT 'unknown',  -- yes / no / conditional / unknown
    attribution     TEXT,                      -- 署名要求
    update_cadence  TEXT,                      -- 上游真实更新频率
    risk_note       TEXT,                      -- 合规 / 稳定性风险提示
    notes           TEXT
);

-- ---------------------------------------------------------------------------
-- 2. 指标字典（产品的核心资产：口径统一靠它）
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS metric (
    metric_code     TEXT PRIMARY KEY,          -- 如 housing.new_idx_yoy
    name_zh         TEXT NOT NULL,
    name_en         TEXT NOT NULL,
    category        TEXT NOT NULL,             -- climate/housing/cost/air/poi/rail/salary
    unit            TEXT,                      -- ℃ / mm / USD / index / count / text
    currency        TEXT,                      -- 货币原始单位（如 USD）
    direction       TEXT,                      -- higher_better / lower_better / neutral
    cadence         TEXT NOT NULL,             -- static/yearly/quarterly/monthly/weekly/daily/hourly
    aggregation     TEXT,                      -- 口径说明：均值/时点值/累计/指数...
    decimals        INTEGER DEFAULT 2,
    source_id       TEXT REFERENCES source(source_id),
    description     TEXT,
    is_public       INTEGER DEFAULT 1          -- 是否允许对外输出（合规开关）
);

CREATE INDEX IF NOT EXISTS idx_metric_cat ON metric(category);

-- ---------------------------------------------------------------------------
-- 3. 城市维表
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS city (
    city_code       TEXT PRIMARY KEY,          -- 6 位行政区划代码，110100
    name            TEXT NOT NULL,             -- 标准短名，北京
    name_en         TEXT,                      -- 英文名（非拼音，见 ccd/names_en.py）
    full_name       TEXT,                      -- 北京市
    province_code   TEXT,
    province_name   TEXT,
    province_en     TEXT,                      -- Guangdong / Inner Mongolia
    region          TEXT,                      -- 华北/东北/华东/华中/华南/西南/西北
    tier            TEXT,                      -- 一线/新一线/二线/三线
    lat             REAL,
    lon             REAL,
    geo_source      TEXT,                      -- 坐标来源（血缘）
    osm_name        TEXT,                      -- OSM area 名称，用于 Overpass 查询
    osm_admin_level TEXT,                      -- 4=直辖市 5=地级市
    is_municipality INTEGER DEFAULT 0,         -- 是否直辖市
    is_active       INTEGER DEFAULT 1,
    updated_at      TEXT
);

CREATE INDEX IF NOT EXISTS idx_city_province ON city(province_code);
CREATE INDEX IF NOT EXISTS idx_city_region   ON city(region);

-- 城市别名（对接不同源的命名差异：英文名 / OSM 名 / 旧名 / 拼音）
CREATE TABLE IF NOT EXISTS city_alias (
    alias       TEXT NOT NULL,
    alias_type  TEXT NOT NULL,                 -- en / osm / pinyin / old / official
    city_code   TEXT NOT NULL REFERENCES city(city_code) ON DELETE CASCADE,
    PRIMARY KEY (alias, alias_type)
);

CREATE INDEX IF NOT EXISTS idx_alias_city ON city_alias(city_code);

-- ---------------------------------------------------------------------------
-- 4. 事实表（长表）
--    period 命名约定：
--      年度  2025          月度  2026-08        季度  2026Q2
--      日度  2026-10-09    时刻  2026-10-09T14
--      滚动窗口  R12M:2026-10-02（截至该日的最近 12 个月）
--      气候窗口  CLIM:2016-2025 （多年气候平均）；月气候平均 CLIM:2016-2025-07
--      静态快照  SNAP:2024-09
--      维表派生  STATIC（只由城市维表计算得到，不随时间变化）
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS city_metric (
    city_code   TEXT NOT NULL REFERENCES city(city_code) ON DELETE CASCADE,
    metric_code TEXT NOT NULL REFERENCES metric(metric_code),
    period      TEXT NOT NULL,
    value       REAL,
    value_text  TEXT,                          -- 文本型指标（如 WHO 分级）
    unit        TEXT,
    confidence  TEXT NOT NULL DEFAULT 'high',  -- high/medium/low/estimated
    source_id   TEXT REFERENCES source(source_id),
    source_ref  TEXT,                          -- 原始 URL 或文件名（血缘）
    is_public   INTEGER DEFAULT 1,
    run_id      INTEGER,
    collected_at TEXT NOT NULL,
    PRIMARY KEY (city_code, metric_code, period)
) WITHOUT ROWID;

CREATE INDEX IF NOT EXISTS idx_cm_metric  ON city_metric(metric_code, period);
CREATE INDEX IF NOT EXISTS idx_cm_period  ON city_metric(period);

-- 修订留痕：更新覆盖时自动记录旧值，供 B 端对账 / 回溯
CREATE TABLE IF NOT EXISTS city_metric_rev (
    rev_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    city_code    TEXT NOT NULL,
    metric_code  TEXT NOT NULL,
    period       TEXT NOT NULL,
    prev_value   REAL,
    prev_value_text TEXT,
    new_value    REAL,
    new_value_text  TEXT,
    run_id       INTEGER,
    changed_at   TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_rev_key ON city_metric_rev(city_code, metric_code, period);

CREATE TRIGGER IF NOT EXISTS trg_city_metric_rev
AFTER UPDATE ON city_metric
WHEN OLD.value IS NOT NEW.value OR OLD.value_text IS NOT NEW.value_text
BEGIN
    INSERT INTO city_metric_rev
        (city_code, metric_code, period, prev_value, prev_value_text,
         new_value, new_value_text, run_id, changed_at)
    VALUES
        (OLD.city_code, OLD.metric_code, OLD.period, OLD.value, OLD.value_text,
         NEW.value, NEW.value_text, NEW.run_id, NEW.collected_at);
END;

-- ---------------------------------------------------------------------------
-- 5. 采集运行日志
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS ingest_run (
    run_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    script       TEXT NOT NULL,                -- bootstrap / update
    mode         TEXT,                         -- full / incremental
    job_code     TEXT,                         -- 数据集代号
    args         TEXT,                         -- 命令行参数快照
    started_at   TEXT NOT NULL,
    finished_at  TEXT,
    status       TEXT NOT NULL DEFAULT 'running',  -- running/ok/partial/empty(0行)/failed
    items_ok     INTEGER DEFAULT 0,            -- 成功城市数
    items_failed INTEGER DEFAULT 0,
    rows_written INTEGER DEFAULT 0,
    rows_skipped INTEGER DEFAULT 0,
    message      TEXT
);

CREATE INDEX IF NOT EXISTS idx_run_started ON ingest_run(started_at);

-- ---------------------------------------------------------------------------
-- 6. 增量更新状态（update.py 的调度游标）
-- ---------------------------------------------------------------------------
-- 两套水位，语义严格分离：
--   成功水位（last_success_at / last_period）
--       只有"完整成功"才推进。它是"数据可信到什么程度"的凭据，也是增量游标。
--       "没抓到就不更新"落在这一侧：抓不全就不推进，游标不会跨过缺失的期。
--   尝试水位（last_attempt_*）
--       每次尝试都记录，回答"最近一次去抓，抓到了没"。
--       这是消费者自己算不出来的信息 —— 他只能看到 period 有多旧，
--       无法区分"上游就是没出新数据"和"我们一周没抓成功"。
CREATE TABLE IF NOT EXISTS update_state (
    job_code      TEXT PRIMARY KEY,
    cadence       TEXT NOT NULL,
    last_success_at TEXT,
    last_period   TEXT,                        -- 已入库的最新期（仅在完整成功时推进）
    last_attempt_at     TEXT,                  -- 最近一次尝试时刻（不论成败）
    last_attempt_ok     INTEGER,               -- 1=完整成功 0=未抓全（异常/0行/部分城失败）
                                               -- 明细（写入行数 / 失败城数）去 ingest_run 查，
                                               -- 此处只留"最近一次尝试成没成"这一个信号
    last_run_id   INTEGER,
    consecutive_failures INTEGER DEFAULT 0,    -- 连续未成功次数；达上限后停止自动重试
    note          TEXT                         -- 最近一次尝试的备注（失败原因）
);

-- ---------------------------------------------------------------------------
-- 7. 对外读视图（API / 导出层）
-- ---------------------------------------------------------------------------
-- 视图先删后建：便于迭代视图定义而不影响已有数据
DROP VIEW IF EXISTS v_metric_latest;
DROP VIEW IF EXISTS v_metric_health;
DROP VIEW IF EXISTS v_dataset_health;
DROP VIEW IF EXISTS v_job_due;

-- 每个城市 × 指标的最新一期
CREATE VIEW v_metric_latest AS
SELECT cm.city_code, c.name AS city_name, cm.metric_code, m.name_en, m.category,
       cm.period, cm.value, cm.value_text, cm.unit, cm.confidence, cm.source_id
FROM city_metric cm
JOIN city   c ON c.city_code = cm.city_code
JOIN metric m ON m.metric_code = cm.metric_code
WHERE cm.period = (
    SELECT MAX(x.period) FROM city_metric x
    WHERE x.city_code = cm.city_code AND x.metric_code = cm.metric_code
);

-- 指标级健康度（细粒度）：每个指标覆盖多少城、最新期、置信度构成
-- confidence_worst = 该指标已入库行中最差的一档，是"能否对外"的判据
CREATE VIEW v_metric_health AS
SELECT m.category,
       cm.metric_code,
       m.name_zh,
       m.name_en,
       m.unit,
       m.cadence        AS cadence_declared,
       m.is_public,
       m.source_id,
       COUNT(DISTINCT cm.city_code) AS cities_covered,
       COUNT(*)                     AS rows_total,
       MIN(cm.period)               AS period_min,
       MAX(cm.period)               AS period_max,
       MAX(cm.collected_at)         AS last_collected,
       SUM(CASE WHEN cm.confidence = 'high'      THEN 1 ELSE 0 END) AS rows_high,
       SUM(CASE WHEN cm.confidence = 'medium'    THEN 1 ELSE 0 END) AS rows_medium,
       SUM(CASE WHEN cm.confidence = 'low'       THEN 1 ELSE 0 END) AS rows_low,
       SUM(CASE WHEN cm.confidence = 'estimated' THEN 1 ELSE 0 END) AS rows_estimated,
       CASE
         WHEN SUM(CASE WHEN cm.confidence = 'low'       THEN 1 ELSE 0 END) > 0 THEN 'low'
         WHEN SUM(CASE WHEN cm.confidence = 'estimated' THEN 1 ELSE 0 END) > 0 THEN 'estimated'
         WHEN SUM(CASE WHEN cm.confidence = 'medium'    THEN 1 ELSE 0 END) > 0 THEN 'medium'
         ELSE 'high'
       END AS confidence_worst
FROM city_metric cm
JOIN metric m ON m.metric_code = cm.metric_code
GROUP BY m.category, cm.metric_code;

-- 数据集健康度（数据集粒度）：一眼判断这个数据集能不能对外交付
--   delivery_status:
--     blocked           含 low 置信行，绝对值不可对外（需先换源）
--     partial           覆盖城市不齐，交付时须标出缺口
--     usable_with_label 有推算值，需标注口径与公式
--     ok                可交付
CREATE VIEW v_dataset_health AS
SELECT v.category,
       COUNT(*)                                 AS metric_count,
       SUM(v.is_public)                         AS metrics_public,
       MIN(v.cities_covered)                    AS cities_min,
       MAX(v.cities_covered)                    AS cities_max,
       ROUND(AVG(v.cities_covered), 1)          AS cities_avg,
       SUM(v.rows_total)                        AS rows_total,
       MAX(v.period_max)                        AS period_max,
       MAX(v.last_collected)                    AS last_collected,
       SUM(v.rows_low)                          AS rows_low,
       SUM(v.rows_estimated)                    AS rows_estimated,
       SUM(CASE WHEN v.confidence_worst IN ('low', 'estimated')
                THEN 1 ELSE 0 END)             AS metrics_flagged,
       SUM(CASE WHEN v.cities_covered < (SELECT COUNT(*) FROM city WHERE is_active = 1)
                THEN 1 ELSE 0 END)             AS metrics_incomplete,
       CASE
         WHEN SUM(v.rows_low) > 0 THEN 'blocked'
         WHEN MIN(v.cities_covered) < (SELECT COUNT(*) FROM city WHERE is_active = 1)
              THEN 'partial'
         WHEN SUM(v.rows_estimated) > 0 THEN 'usable_with_label'
         ELSE 'ok'
       END AS delivery_status
FROM v_metric_health v
GROUP BY v.category;

-- 更新调度视图：一个数据集此刻"该不该跑"，以及"是不是已经悄悄坏了"
--   retry_pending       上次没抓全且还有重试额度 → 不等周期，立即重试补齐
--   is_due              现在应该跑它吗
--   is_stale            严重超期（跑过但超过 1.5 × 周期未成功）→ 该报警了
--                       尚未跑过第一轮的不算超期，否则全新库会满屏误报
--   两个 days_since_* 的差值，用来区分"还没轮到它"和"跑了很多次但一直没成功"
-- 注：重试上限 5 与 ccd/db.py 的 MAX_RETRY 必须保持一致
CREATE VIEW v_job_due AS
SELECT b.*,
       CASE WHEN COALESCE(b.last_attempt_ok, 1) = 0
                 AND COALESCE(b.consecutive_failures, 0) < 5
            THEN 1 ELSE 0 END AS retry_pending,
       CASE
         WHEN COALESCE(b.last_attempt_ok, 1) = 0
              AND COALESCE(b.consecutive_failures, 0) < 5 THEN 1
         WHEN b.last_attempt_at    IS NULL                    THEN 1
         WHEN b.cadence            = 'static'                 THEN 0
         WHEN b.last_success_at    IS NULL                    THEN 0
         WHEN b.days_since_success >= b.cadence_days          THEN 1
         ELSE 0
       END AS is_due,
       CASE
         WHEN b.cadence = 'static'                                        THEN 0
         WHEN b.last_attempt_at IS NULL                                   THEN 0
         WHEN b.last_success_at IS NULL                                   THEN 1
         WHEN b.days_since_success > b.cadence_days * 1.5                 THEN 1
         ELSE 0
       END AS is_stale
FROM (
    SELECT s.job_code,
           s.cadence,
           s.last_success_at,
           s.last_attempt_at,
           s.last_attempt_ok,
           s.last_period,
           s.last_run_id,
           s.consecutive_failures,
           s.note,
           CAST(julianday(datetime('now','localtime'))
                - julianday(COALESCE(s.last_success_at, '1970-01-01')) AS INTEGER)
             AS days_since_success,
           CAST(julianday(datetime('now','localtime'))
                - julianday(COALESCE(s.last_attempt_at, '1970-01-01')) AS INTEGER)
             AS days_since_attempt,
           CASE s.cadence
                WHEN 'hourly'    THEN 1/4.0
                WHEN 'daily'     THEN 1
                WHEN 'weekly'    THEN 7
                WHEN 'monthly'   THEN 30
                WHEN 'quarterly' THEN 90
                WHEN 'yearly'    THEN 365
                ELSE 1e9
           END AS cadence_days
    FROM update_state s
) b;
