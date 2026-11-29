#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
把数据仓库导出成前端可直接消费的 JSON（中英双语）。

设计取舍
--------
* 只导出 `is_public=1` 的指标；low 置信度一律不进（见 DATA_OPS 1.3）
* 排除三类"指标存在但不能当单值用"的情况：
    - geo.cities_within_*  在 20 城样本内计算，会系统性低估（DATA_OPS 1.5）
    - cost.transport_*     上游字段错位，已整体降为 low
    - climate.temp_monthly_avg  是 12 个月序列（每城 12 行），不是单值
* 每个指标带 period / period_label / caution，让前端能**显性标注数据新旧**，
  这是数据服务方和"随便画个图"的区别所在。
* 双语不是"翻译一遍 UI"：指标单位、期号、来源、口径警示全部来自数据层，
  前端只负责按语种挑选字段。**英文缺失等于数据缺失**，故中文有的英文都必须有。
* 币种：库里的 cost/salary 一律 USD（Numbeo 原口径）。这里**不做换算**，
  只导出 `currency` 与 `meta.fx`，由前端按语种换算 —— 换汇率不必重跑采集。

用法：
  python export_web.py [--db PATH] [--out PATH] [--fx 6.70]
"""
import argparse
import json
import os
import sqlite3
import sys
from datetime import datetime, date

sys_path = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, sys_path)

from ccd.names_en import REGION_EN, TIER_EN, city_en, province_en   # noqa: E402

DEFAULT_OUT = os.path.join(os.path.dirname(sys_path), "web", "data.json")
FX_CACHE = os.path.join(sys_path, "data", "fx.json")
FX_FALLBACK = 6.90            # 联网失败时的兜底值，会标记 stale

# 不能进地图的指标 → (中文原因, 英文原因)
AIR_REASON = ("CAMS 模式在中国区系统性偏高（实测北京约为官方口径 2.8 倍），"
              "绝对值不可对外，待换源 WAQI 后重新开放",
              "CAMS overstates pollution in China (measured ~2.8x the official "
              "Beijing figure); absolute values withheld until the WAQI source lands")
POI_REASON = ("OSM 的中国 POI 数量与城市实际规模脱节（郑州 102 家餐厅、桂林 249 家、"
              "邯郸 0 家），实际度量的是志愿者活跃度而非城市活力，待换源腾讯位置服务",
              "OSM POI counts do not track real city size (Zhengzhou 102 restaurants "
              "vs Guilin 249 vs Handan 0); they measure mapper activity, not urban "
              "vitality. Awaiting a Tencent LBS source")
EXCLUDE = {
    # --- Numbeo 众包整套移出（2026-10-18 用户定调：只要官方八大类） ---
    # 用户原话：「只要八大类，其他的不要了」。判定依据是两条准入标准：
    #   ①对了解一座陌生城市有代表性 ②在政府文件或网络中都能查到
    # Numbeo 这套两条都过不了：中国城市单项贡献者常仅 1~2 人，
    # 且多城共用同一数值（填充指纹），在原站也无法逐条核对。
    # 数据保留在 city_metric 里，随时可供交叉校验，只是不进入对外视图。
    "cost.meal_inexpensive":   ("众包快照，单项贡献者常仅 1~2 人，不可查证；官方口径见「消费结构」",
                                "Crowdsourced snapshot with often 1-2 contributors per "
                                "item and no verifiable provenance; see Spending instead"),
    "cost.meal_midrange_2p":   ("众包快照，多城共用同一数值（填充指纹）；官方口径见「消费结构」",
                                "Crowdsourced snapshot with identical values shared "
                                "across cities; see Spending instead"),
    "cost.cappuccino":         ("众包快照，单品价格不构成生活面向；官方口径见「消费结构」",
                                "Crowdsourced snapshot; a single item price is not a "
                                "life domain; see Spending instead"),
    "cost.rent_1br_centre":    ("众包快照，不可查证。注意：八大类的「居住」含自有住房折算租金，"
                                "与此项口径不同",
                                "Crowdsourced and unverifiable. Note: the official "
                                "Housing category imputes owner-occupied rent"),
    "cost.rent_1br_outside":   ("众包快照，不可查证；且与八大类「居住」口径不同",
                                "Crowdsourced and unverifiable; differs in definition "
                                "from the official Housing category"),
    "cost.rent_3br_centre":    ("众包快照，不可查证；且与八大类「居住」口径不同",
                                "Crowdsourced and unverifiable; differs in definition "
                                "from the official Housing category"),
    "cost.price_sqm_centre":   ("众包快照的房产单价，不可查证；官方口径见省/市统计年鉴商品房均价",
                                "Crowdsourced property price, unverifiable; the official "
                                "figure sits in provincial/municipal yearbooks"),
    "cost.rent_to_income":     ("派生项，两个上游都是众包快照，误差相乘",
                                "Derived from two crowdsourced inputs; errors compound"),
    "cost.salary_net_monthly": ("众包快照的税后月薪，不可查证；官方口径见各市统计公报"
                                "「居民人均可支配收入」",
                                "Crowdsourced net salary, unverifiable; the official "
                                "figure is per-capita disposable income in city bulletins"),
    # --- 单品食品价格：数据在库，但不作为对外维度 ---
    # 米面蛋奶肉属于可贸易商品，全国价差本来就小；且与城市能级的秩相关只有
    # 0.12–0.20（见 check_cost.py），对"了解一座陌生城市"几乎没有增量信息。
    # 保留在库里以备交叉校验，只是不进入对外视图。
    "cost.rice_1kg":    ("单品食品，与城市能级 ρ≈0.12–0.20，不作对外维度",
                         "Single commodity; ρ vs city tier is 0.12–0.20, not a dimension"),
    "cost.milk_1l":     ("单品食品，与城市能级 ρ≈0.12–0.20，不作对外维度",
                         "Single commodity; ρ vs city tier is 0.12–0.20, not a dimension"),
    "cost.eggs_12":     ("单品食品，与城市能级 ρ≈0.12–0.20，不作对外维度",
                         "Single commodity; ρ vs city tier is 0.12–0.20, not a dimension"),
    "cost.chicken_1kg": ("单品食品，与城市能级 ρ≈0.12–0.20，不作对外维度",
                         "Single commodity; ρ vs city tier is 0.12–0.20, not a dimension"),
    # --- 房价指数：是月度变化率，不是房价水平 ---
    "housing.new_idx_yoy":    ("同比指数（上年同月=100），是涨跌幅不是房价，与居住成本混排会误读",
                               "YoY index (same month last year = 100): a rate of change, "
                               "not a price level"),
    "housing.new_idx_mom":    ("环比指数（上月=100），是涨跌幅不是房价，与居住成本混排会误读",
                               "MoM index (last month = 100): a rate of change, not a price level"),
    "housing.second_idx_yoy": ("同比指数（上年同月=100），是涨跌幅不是房价，与居住成本混排会误读",
                               "YoY index (same month last year = 100): a rate of change, "
                               "not a price level"),
    "housing.second_idx_mom": ("环比指数（上月=100），是涨跌幅不是房价，与居住成本混排会误读",
                               "MoM index (last month = 100): a rate of change, not a price level"),
    # --- 日常类两项：既不满足「有代表性」，也不满足「可查证」 ---
    # 宽带：中国移动官方公告（2025-06-05）跨省宽带 300M 30 元 / 500M 40 元 /
    #   1000M 60 元每月，全国统一。集团统一定价的产品，城市差异不足两成，
    #   而库内极差 7.7 倍（银川 39 元 ~ 呼和浩特 303 元），差值全部是噪声。
    # 健身房：中国主流是年卡预付，月卡是溢价选项而非主流支付方式；
    #   库内极差 10 倍（淄博 81 元 ~ 南通 809 元），与城市能级 ρ 仅 0.34。
    "cost.broadband_monthly": ("全国统一定价产品，城市真实差异不足 20%，库内 7.7 倍极差为噪声",
                               "Nationally priced: real inter-city spread is under 20%, "
                               "so our 7.7x spread is noise"),
    "cost.gym_monthly":       ("月卡只是年卡的溢价选项，不代表主流支出；库内极差 10 倍，ρ 仅 0.34",
                               "Monthly pass is a premium option on annual cards, not the "
                               "typical spend; 10x spread, ρ vs city tier only 0.34"),
    "cost.transport_monthly":  ("上游交通字段错位（月票低于单程票），不可用",
                                "Upstream transport fields are misaligned "
                                "(monthly pass costs less than a single ticket)"),
    "cost.transport_oneway":   ("上游交通字段错位（量级偏离一个数量级），不可用",
                                "Upstream transport fields are off by an order of magnitude"),
    "climate.temp_monthly_avg": ("是 12 个月序列（每城 12 行），不能当单值指标",
                                 "A 12-month series (12 rows per city), not a scalar metric"),
    "air.pm25_annual":         AIR_REASON,
    "air.pm10_annual":         AIR_REASON,
    "air.pm25_exceed_days":    AIR_REASON,
    "air.pm25_max_daily":      AIR_REASON,
    "poi.restaurant_count":    POI_REASON,
    "poi.cafe_count":          POI_REASON,
    "poi.fastfood_count":      POI_REASON,
    "poi.hotel_count":         POI_REASON,
    "poi.attraction_count":    POI_REASON,
    "poi.museum_count":        POI_REASON,
    "poi.marketplace_count":   POI_REASON,
}

# 全量（337 城）后新增的口径警示
EXTRA_CAUTION = {
    "geo.cities_within_300km": ("仅统计地级市，未含县级市，数值系统性偏低",
                                "Prefecture-level cities only; county-level cities "
                                "excluded, so counts read low"),
    "geo.cities_within_800km": ("仅统计地级市，未含县级市，数值系统性偏低",
                                "Prefecture-level cities only; county-level cities "
                                "excluded, so counts read low"),
}

CATEGORY = {
    # 只留官方口径。三大类全部来自政府文件：
    #   spend   居民人均消费支出八大类（统计公报 / 统计年鉴 / 调查总队）
    #   climate NASA POWER 再分析（公开科研数据）
    #   geo     民政部区划 + 自有计算
    # Numbeo 众包那套（吃饭/居住/收入）已整体移出对外视图，数据留在库里。
    "spend":   ("消费结构", "Spending", 10),
    # 城镇常住居民口径：与「消费结构」并列的第二套口径，独立成组、单独标注。
    # 绝不与全体居民同组 —— 两套口径的人口范围不同，混排出来的排行没有意义。
    "spend_urban": ("消费结构·城镇口径", "Spending (urban residents)", 15),
    "climate": ("气候", "Climate", 20),
    "geo":     ("城市位置", "Location", 30),
}

# 类内显式排序：官方八大类有固定次序，不许被中文名排序打乱
METRIC_RANK = {
    "spend.total": 0,
    "spend.food": 1,
    "spend.clothing": 2,
    "spend.housing": 3,
    "spend.household": 4,
    "spend.transport": 5,
    "spend.edu_culture": 6,
    "spend.health": 7,
    "spend.other": 8,
    "spend_urban.total": 0,
    "spend_urban.food": 1,
    "spend_urban.clothing": 2,
    "spend_urban.housing": 3,
    "spend_urban.household": 4,
    "spend_urban.transport": 5,
    "spend_urban.edu_culture": 6,
    "spend_urban.health": 7,
    "spend_urban.other": 8,
    "income.disposable": 9,
    "income_urban.disposable": 9,
}

SOURCE_LABEL = {
    "numbeo_snapshot": "Numbeo 口径 · 第三方快照",
    "openmeteo_air":   "Open-Meteo · CAMS 模式数据",
    "nasa_power":      "NASA POWER · MERRA-2 再分析",
    "openmeteo_climate": "Open-Meteo · ERA5 再分析",
    "stats70_house":   "国家统计局 70 城房价指数",
    "osm_overpass":    "OpenStreetMap 贡献者",
    "modood_admin":    "民政部公开区划",
    "derived":         "派生指标（由同源数据计算）",
    "stats_bulletin":  "各市国民经济和社会发展统计公报",
    "stats_yearbook":  "各市统计年鉴",
    "province_yearbook": "省级统计年鉴（分市住户调查表）",
    "survey_team":     "国家统计局各级调查总队",
}
SOURCE_LABEL_EN = {
    "numbeo_snapshot": "Numbeo basis · third-party snapshot",
    "openmeteo_air":   "Open-Meteo · CAMS modelled data",
    "nasa_power":      "NASA POWER · MERRA-2 reanalysis",
    "openmeteo_climate": "Open-Meteo · ERA5 reanalysis",
    "stats70_house":   "NBS 70-city home price index",
    "osm_overpass":    "OpenStreetMap contributors",
    "modood_admin":    "MCA administrative divisions",
    "derived":         "Derived from same-source data",
    "stats_bulletin":  "City statistical communiqué",
    "stats_yearbook":  "City statistical yearbook",
    "province_yearbook": "Provincial yearbook (by-city table)",
    "survey_team":     "NBS survey offices",
}

# 指标级警示：口径本身的局限，必须与数值同时展示
CAUTION = {
    "openmeteo_air": ("模式数据，中国区系统性偏高，仅可做城市间相对比较",
                      "Modelled data, systematically high over China; "
                      "use for city-to-city comparison only"),
    "numbeo_snapshot": (
        "众包数据，中国城市贡献者极少（单项常仅 1~2 人），个别城市可能偏离数倍，"
        "且多城出现完全相同数值、疑为填充。仅可作量级参考",
        "Crowdsourced with very few contributors per Chinese city item (often 1–2). "
        "Some city values may be off several-fold, and identical values shared across "
        "cities suggest imputation. Order of magnitude only"),
    "derived": (
        "由同源数据计算得出，因此继承了源数据的全部误差",
        "Computed from same-source data; inherits all of its error"),
    # 八大类的口径提示，比什么都重要：它回答「这里的人怎么生活」，
    # 不回答「这里的东西多贵」。居住支出含自有住房折算租金，
    # 自有住房比例高的城市会被折算抬高 —— 是口径，不是异常。
    "stats_bulletin": (
        "住户调查口径的人均消费支出，回答「这里的人钱花在哪」，不等于物价水平。"
        "居住支出含自有住房折算租金，自有住房比例高的城市会被抬高",
        "Per-capita consumption from the household survey: it shows where people's "
        "money goes, not how expensive things are. Housing imputes owner-occupied "
        "rent, which inflates cities with high home-ownership"),
    "stats_yearbook": (
        "住户调查口径的人均消费支出，回答「这里的人钱花在哪」，不等于物价水平。"
        "居住支出含自有住房折算租金，自有住房比例高的城市会被抬高",
        "Per-capita consumption from the household survey: it shows where people's "
        "money goes, not how expensive things are. Housing imputes owner-occupied "
        "rent, which inflates cities with high home-ownership"),
    "province_yearbook": (
        "省级年鉴的分市表，比当年公报晚一年，故同一指标里会混有 2024 与 2025 两年" "数据，每城按自身取数年份标注；表内列名口径须逐表核对（有的省只给城镇口径）",
        "Provincial yearbook by-city table. It lags the current communiqué by a year, "
        "so a single metric can mix 2024 and 2025 values; each city is labelled with "
        "the year it actually comes from"),
    "survey_team": (
        "住户调查原始生产方发布，口径与统计公报一致；季度数据为累计值",
        "Published by the survey office that produces the raw data; same basis as "
        "the city communiqué. Quarterly figures are year-to-date"),
    "osm_overpass": ("OSM 中国区覆盖不均，一线较全、三四线稀疏",
                     "OSM coverage in China is uneven: dense in tier-1, sparse in tier-3/4"),
    "nasa_power": ("MERRA-2 网格：平原误差 <1.5℃，青藏高原偏低约 3℃",
                   "MERRA-2 grid: <1.5°C error on plains, about 3°C low on the "
                   "Tibetan Plateau"),
}

# 数据说明表里用的一句话版：只保留"能不能用"的判断，细节留给提示条
CAUTION_SHORT = {
    "numbeo_snapshot": ("众包样本极少，仅作量级参考",
                        "Crowdsourced, tiny samples; order of magnitude only"),
    "derived": ("沿用上游误差", "Inherits upstream error"),
    "stats_bulletin": ("支出结构，非物价水平；居住含自有房折算租金",
                       "Spending mix, not price level; housing imputes owner-occupied rent"),
    "stats_yearbook": ("支出结构，非物价水平；居住含自有房折算租金",
                       "Spending mix, not price level; housing imputes owner-occupied rent"),
    "province_yearbook": ("年鉴表，多数为 2024 年数据；支出结构非物价水平",
                          "Yearbook table, mostly 2024 data; spending mix, not price level"),
    "survey_team": ("与公报同口径；季度为累计值",
                    "Same basis as bulletin; quarterly is year-to-date"),
}

# 表格里用的短名，避免来源列换行
SOURCE_SHORT = {
    "numbeo_snapshot": "Numbeo 快照",
    "openmeteo_air":   "Open-Meteo CAMS",
    "nasa_power":      "NASA POWER",
    "openmeteo_climate": "Open-Meteo ERA5",
    "stats70_house":   "统计局 70 城",
    "osm_overpass":    "OpenStreetMap",
    "modood_admin":    "民政部区划",
    "derived":         "派生计算",
    "stats_bulletin":  "市统计公报",
    "stats_yearbook":  "市统计年鉴",
    "province_yearbook": "省统计年鉴",
    "survey_team":     "调查总队",
}
SOURCE_SHORT_EN = {
    "numbeo_snapshot": "Numbeo",
    "openmeteo_air":   "OM·CAMS",
    "nasa_power":      "NASA POWER",
    "openmeteo_climate": "OM·ERA5",
    "stats70_house":   "NBS 70-city",
    "osm_overpass":    "OSM",
    "modood_admin":    "MCA",
    "derived":         "Derived",
    "stats_bulletin":  "City bulletin",
    "stats_yearbook":  "City yearbook",
    "province_yearbook": "Prov. yearbook",
    "survey_team":     "Survey team",
}

# 单位：库里存的是英文记号，中文界面需要中文记法
UNIT_ZH = {
    "USD": "元", "USD/m²": "元/㎡", "℃": "℃", "mm": "毫米",
    "days": "天", "index": "指数", "ratio": "比值", "count": "个", "km": "公里",
}
UNIT_EN = {
    "USD": "USD", "USD/m²": "USD/m²", "℃": "°C", "mm": "mm",
    "days": "days", "index": "index", "ratio": "ratio", "count": "count", "km": "km",
}

MONTH_EN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
            "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def period_label(p):
    """把 4 种形态的期号翻译成人话（中/英）。"""
    if not p:
        return "未知期", "unknown period"
    if p.startswith("SNAP:"):
        d = p[5:]
        return f"{d} 快照", f"{_m_en(d)} snapshot"
    if p.startswith("R12M:"):
        d = p[5:]
        return f"截至 {d} 的 12 个月", f"12 months to {_m_en(d)}"
    if p.startswith("CLIM:"):
        body = p[5:]                       # 2016-2025-12
        years = body.split("-")
        if len(years) >= 2:
            return f"{years[0]}–{years[1]} 年平均", f"{years[0]}–{years[1]} average"
        return body, body
    if p == "STATIC":
        return "静态", "static"
    if len(p) == 7 and p[4] == "-":
        y, m = p[:4], int(p[5:])
        return f"{y} 年 {m} 月", f"{MONTH_EN[m - 1]} {y}"
    return p, p


def _m_en(d):
    """2024-09 → Sep 2024；解析失败原样返回。"""
    try:
        y, m = d.split("-")[:2]
        return f"{MONTH_EN[int(m) - 1]} {y}"
    except Exception:
        return d


def fmt_value(v, decimals):
    if v is None:
        return None
    d = decimals if decimals is not None else 1
    if abs(v) >= 1000:
        return round(v, 0)
    return round(v, d)


def load_fx(manual=None):
    """USD→CNY 汇率。优先命令行，其次本地缓存，最后联网；都失败用兜底值。"""
    today = date.today().isoformat()
    if manual:
        return {"usdCny": float(manual), "date": today,
                "source": "manual", "stale": False}
    if os.path.exists(FX_CACHE):
        try:
            with open(FX_CACHE, encoding="utf-8") as f:
                c = json.load(f)
            if c.get("usdCny"):
                return {**c, "stale": c.get("date") != today}
        except Exception:
            pass
    try:
        import requests
        r = requests.get("https://open.er-api.com/v6/latest/USD", timeout=12)
        rate = r.json()["rates"]["CNY"]
        fx = {"usdCny": round(float(rate), 4), "date": today,
              "source": "exchangerate-api.com", "stale": False}
        os.makedirs(os.path.dirname(FX_CACHE), exist_ok=True)
        with open(FX_CACHE, "w", encoding="utf-8") as f:
            json.dump(fx, f, ensure_ascii=False)
        return fx
    except Exception:
        return {"usdCny": FX_FALLBACK, "date": today,
                "source": "fallback", "stale": True}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.path.join(sys_path, "data", "citydata.db"))
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--fx", default=None, help="覆盖 USD→CNY 汇率，如 6.70")
    a = ap.parse_args()

    conn = sqlite3.connect(a.db)
    conn.row_factory = sqlite3.Row

    # 城市英文名在库里（由 ccd.names_en 回填）；新库或新城市未填时现场补齐
    cols = {r[1] for r in conn.execute("PRAGMA table_info(city)")}
    need = (not ("name_en" in cols and "province_en" in cols)) or bool(
        conn.execute("SELECT 1 FROM city WHERE name_en IS NULL OR name_en='' LIMIT 1").fetchone())
    if need:
        from ccd.names_en import backfill
        backfill(conn)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(city)")}
    has_en = "name_en" in cols and "province_en" in cols

    cities = []
    sel = ("city_code, name, province_name, region, tier, lat, lon"
           + (", name_en" if has_en else ""))
    for r in conn.execute(
            f"""SELECT {sel} FROM city
                WHERE is_active=1 AND lat IS NOT NULL ORDER BY city_code"""):
        c = dict(r)
        c["nameEn"] = c.pop("name_en", None) or city_en(c["name"])
        c["provinceEn"] = (province_en(c["province_name"]))
        c["regionEn"] = REGION_EN.get(c["region"] or "", c["region"] or "")
        c["tierEn"] = TIER_EN.get(c["tier"] or "", c["tier"] or "")
        cities.append(c)

    # ---- 指标清单：以库里登记的为准，再套排除规则 ----
    metrics, seen = [], []
    for r in conn.execute(
        """SELECT metric_code, name_zh, name_en, category, unit, currency, direction,
                  decimals, source_id, description, is_public
           FROM metric ORDER BY metric_code"""):
        code = r["metric_code"]
        if not r["is_public"] or code in EXCLUDE:
            continue
        stat = conn.execute(
            """SELECT COUNT(DISTINCT city_code) n, MAX(period) period
               FROM city_metric WHERE metric_code=? AND value IS NOT NULL
                 AND confidence <> 'low'""",
            (code,)).fetchone()
        if not stat["n"]:
            continue
        cat = r["category"]
        cat_name, cat_en, cat_order = CATEGORY.get(cat, (cat, cat, 99))
        src = r["source_id"]
        unit = r["unit"] or ""
        pl_zh, pl_en = period_label(stat["period"])
        cau = CAUTION.get(src, ("", "")) or EXTRA_CAUTION.get(code, ("", ""))
        metrics.append({
            "code": code,
            "name": r["name_zh"],
            "nameEn": r["name_en"] or r["name_zh"],
            "unit": unit,
            "unitZh": UNIT_ZH.get(unit, unit),
            "unitEn": UNIT_EN.get(unit, unit),
            "currency": r["currency"] or "",
            "category": cat,
            "categoryName": cat_name,
            "categoryNameEn": cat_en,
            "order": cat_order,
            "direction": r["direction"],
            "period": stat["period"],
            "periodLabel": pl_zh,
            "periodLabelEn": pl_en,
            "source": SOURCE_LABEL.get(src, src),
            "sourceEn": SOURCE_LABEL_EN.get(src, src),
            "sourceShort": SOURCE_SHORT.get(src, src),
            "sourceShortEn": SOURCE_SHORT_EN.get(src, src),
            "caution": cau[0],
            "cautionEn": cau[1],
            # 表格里用短版：14 个成本指标共用同一段长文案会把表撑得过重，
            # 完整风险披露留给指标标题下的提示条。
            "cautionShort": CAUTION_SHORT.get(src, cau)[0],
            "cautionShortEn": CAUTION_SHORT.get(src, cau)[1],
            "cities": stat["n"],
            "decimals": r["decimals"],
        })
        seen.append(code)

    # 类内顺序不能靠中文名排（"其他用品"会跑到"交通通信"前面）。
    # 八大类的次序是官方定的，原样照搬：总量在前，其后按消费支出统计口径排列。
    metrics.sort(key=lambda m: (m["order"], METRIC_RANK.get(m["code"], 90), m["name"]))

    # ---- 城市 × 指标的值（取各城最新期，且剔除 low 置信度）----
    # low = 已知系统性偏差、不可对外（见 DATA_OPS 1.3）。例：air 全量来自 CAMS，
    # 中国区 PM2.5 约为官方口径 2.8 倍，故整维度不进前端，待换源后重新开放。
    #
    # 期号必须逐值带走：省级年鉴的分市表比当年公报晚一年，同一指标里会同时存在
    # 2025（公报）与 2024（年鉴）两组数。指标级 period 只能取 MAX，若不单独标，
    # 界面会把 2024 的数说成 2025 —— 这是隐性混期，比缺数据更坏。
    # 只在「与指标默认年份不一致」时才写 vp，避免 337×19 全量膨胀。
    metric_year = {m["code"]: (m["period"] or "")[:4] for m in metrics}
    vals, vperiod, year_mix = {}, {}, {}
    q = """SELECT city_code, metric_code, value, period FROM v_metric_latest
           WHERE metric_code IN (%s) AND confidence <> 'low'""" % ",".join("?" * len(seen))
    for r in conn.execute(q, seen):
        vals.setdefault(r["city_code"], {})[r["metric_code"]] = fmt_value(
            r["value"], next((m["decimals"] for m in metrics
                              if m["code"] == r["metric_code"]), 1))
        yr = (r["period"] or "")[:4]
        if yr:
            mix = year_mix.setdefault(r["metric_code"], {})
            mix[yr] = mix.get(yr, 0) + 1
        if yr and yr != metric_year.get(r["metric_code"]):
            vperiod.setdefault(r["city_code"], {})[r["metric_code"]] = yr

    for c in cities:
        c["v"] = vals.get(c["city_code"], {})
        if c["city_code"] in vperiod:
            c["vp"] = vperiod[c["city_code"]]

    # 一个指标里混了多个年份时，把构成告诉前端（供标题下方如实提示）
    for m in metrics:
        mix = year_mix.get(m["code"]) or {}
        if len(mix) > 1:
            m["yearMix"] = dict(sorted(mix.items(), reverse=True))


    # ---- 指标与城市能级的秩相关（只算支出类）----
    # 用官方 2025 分级当**外部标尺**：ρ 高说明这个指标确实跟着城市能级走，
    # 排名的高低能代表城市实际支出水平；ρ 低说明它跟城市能级没关系。
    # 只算 spend —— 气温、海拔与能级本来就无关，算了会误导。
    from ccd.stats import tier_agreement
    for m in metrics:
        if m["category"] != "spend":
            continue
        rho = tier_agreement([(c["tier"], c["v"].get(m["code"])) for c in cities
                              if c["v"].get(m["code"]) is not None])
        if rho is not None:
            m["tierRho"] = round(rho, 2)

    # ---- 每个指标的极值（前端定色阶用）----
    for m in metrics:
        nums = [c["v"][m["code"]] for c in cities
                if c["v"].get(m["code"]) is not None]
        m["min"] = min(nums) if nums else None
        m["max"] = max(nums) if nums else None

    rows = conn.execute("SELECT COUNT(*) FROM city_metric").fetchone()[0]
    fx = load_fx(a.fx)

    payload = {
        "meta": {
            "generated": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "cityCount": len(cities),
            "metricCount": len(metrics),
            "dbRows": rows,
            "fx": fx,
            "excluded": [{"code": k, "reason": v[0], "reasonEn": v[1]}
                         for k, v in EXCLUDE.items()],
        },
        "categories": [{"key": k, "name": v[0], "nameEn": v[1], "order": v[2]}
                       for k, v in sorted(CATEGORY.items(), key=lambda x: x[1][2])],
        "metrics": metrics,
        "cities": cities,
    }

    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))

    size = os.path.getsize(a.out)
    print(f"导出 {len(cities)} 城 · {len(metrics)} 指标 · "
          f"{rows:,} 行源数据 → {a.out} ({size / 1024:.1f} KB)")
    print(f"  汇率：1 USD = {fx['usdCny']} CNY（{fx['date']} · {fx['source']}"
          f"{' · 已过期' if fx.get('stale') else ''}）")
    cats = {}
    for m in metrics:
        cats[m["categoryName"]] = cats.get(m["categoryName"], 0) + 1
    print("  分类：" + " · ".join(f"{k}{v}" for k, v in cats.items()))
    ex = payload["meta"]["excluded"]
    if ex:
        print(f"  排除 {len(ex)} 个：" + "、".join(e["code"] for e in ex))


if __name__ == "__main__":
    main()
