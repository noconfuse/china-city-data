# -*- coding: utf-8 -*-
"""
数据字典：数据源登记（source）+ 指标定义（metric）+ 采集任务（job）。

这是整个数据服务层的"口径中心"——任何对外输出都必须先在这里登记，
才能保证同一指标在所有城市、所有时间点上口径一致。
"""
from dataclasses import dataclass, field


# ---------------------------------------------------------------------------
# 1. 数据源登记
# ---------------------------------------------------------------------------
@dataclass
class Source:
    source_id: str
    name: str
    homepage: str = ""
    provider: str = ""
    license: str = ""
    commercial_use: str = "unknown"     # yes / no / conditional / unknown
    attribution: str = ""
    update_cadence: str = ""
    risk_note: str = ""


SOURCES = [
    Source(
        "modood_admin", "全国行政区划（开源）",
        "https://github.com/modood/Administrative-divisions-of-China",
        "GitHub 社区 / 民政部公开数据", "MIT", "yes",
        "无需署名", "随民政部区划调整",
        "第三方整理，区划调整存在滞后",
    ),
    Source(
        "stats70_house", "70 城住宅价格指数",
        "https://github.com/hugohe3/70cityprice",
        "国家统计局 → 开源仓库清洗", "公开统计口径", "conditional",
        '标注「国家统计局70城房价指数」', "月度",
        "开源仓库为第三方清洗，与统计局原始发布需定期比对",
    ),
    Source(
        "nasa_power", "NASA POWER 气象再分析（MERRA-2）",
        "https://power.larc.nasa.gov/docs/services/api/temporal/daily/",
        "NASA LaRC POWER / MERRA-2", "Public Domain (NASA)", "commercial_ok",
        "NASA 官方要求标注数据来源 POWER/LaRC", "年更",
        "实测精度：平原城市误差 <1.5℃（北京 −0.9、哈尔滨 +0.2、三亚 −1.4），"
        "青藏高原系统性偏低约 3℃（拉萨 4.9 vs 实况 8.0）——网格模式难以刻画高原地形。"
        "选用它而非 Open-Meteo：后者 archive/climate 两个端点在共享出口 IP 上长期 429，"
        "每小时只放行约 100 个坐标点，337 城无法稳定取齐",
    ),
    Source(
        "openmeteo_air", "Open-Meteo 空气质量（CAMS）",
        "https://open-meteo.com/en/docs/air-quality-api", "Open-Meteo (CAMS)", "CC-BY 4.0",
        "conditional", "需署名 Open-Meteo / CAMS", "小时级",
        "【重要】CAMS 全球模式在中国区数值系统性偏高（北京实测年均约为官方口径 2.8 倍），"
        "仅可用于相对比较，绝对值不可直接对外；商用前须替换为中国环境监测总站或和风天气",
    ),
    Source(
        "numbeo_snapshot", "生活成本数据集（Numbeo 口径）",
        "https://github.com/ankitlehra/China-Living-Costs-Tableau",
        "Numbeo → 第三方整理快照", "CC-BY-SA 4.0", "conditional",
        "需署名 Numbeo", "不定期",
        "众包口径 + 快照数据（2024-09），存在反常识值（如苏州房租收入比高于北京），"
        "必须建立复核机制；长期应自建采集。【2026-10-16 交叉核验】交通类字段整体不可用"
        "（月票低于单程票、量级偏离现实一个数量级），该区段字段疑似错位；"
        "餐饮/房租/薪酬三组字段量级正常可用。",
    ),
    Source(
        "osm_overpass", "OpenStreetMap POI（Overpass API）",
        "https://overpass-api.de/", "OpenStreetMap 贡献者", "ODbL 1.0", "conditional",
        "需署名 © OpenStreetMap contributors；分发衍生数据库须同许可开源", "持续变动",
        "中国区覆盖不均（一线可用、三四线稀疏），仅可作相对参考；"
        "对外分发衍生库须遵循 ODbL 相同许可",
    ),
    Source(
        "cr12306", "全国铁路车次数据（12306 采集）",
        "https://github.com/HerbertHe/cr-12306-train-info",
        "12306 → 开源仓库日更落盘", "公开数据", "conditional",
        "需注明数据来源", "日更（快照约季度级）",
        "非官方接口，字段口径可能变动；仓库快照日期可能滞后一个月以上",
    ),
    Source(
        "openmeteo_geo", "Open-Meteo 地理编码",
        "https://open-meteo.com/en/docs/geocoding-api", "Open-Meteo (GeoNames)", "CC-BY 4.0",
        "conditional", "需署名 Open-Meteo / GeoNames", "静态",
        "用于城市中心点坐标解析；个别城市点位可能落到旧称或邻区，需抽检",
    ),
    Source(
        "derived", "平台派生指标",
        "", "本平台", "自有", "yes", "", "",
        "由其他指标计算得到，confidence 标记为 estimated，须可溯源至上游指标",
    ),

    # ---- 居民消费支出与收入：官方住户调查体系的三条发布渠道 ----
    # 三者同属国家统计局《住户收支与生活状况调查方案》，八大类定义全国统一，
    # 差异只在"披露深度"与"发布位置"，不在口径。可以同库共存、互相补位。
    Source(
        "stats_bulletin", "市级统计公报（居民收支部分）",
        "", "各市统计局 / 国家统计局各市调查队", "法定主动公开", "yes",
        "标注「XX市20XX年国民经济和社会发展统计公报」", "年度（3–4 月）",
        "法定必须公开，多为 HTML 正文，部分附「居民收支构成」表。"
        "披露深度极不一致：完整八类 / 只列 4 类 / 只有总数，且同一份公报内"
        "城镇与农村的类目常常不对称。禁止用搜索摘要判断有无表格——摘要不渲染表，会系统性低估。",
    ),
    Source(
        "stats_yearbook", "市级统计年鉴（人民生活篇）",
        "", "各市统计局", "法定主动公开", "yes",
        "标注《XX统计年鉴20XX》表号", "年度（滞后约 1 年）",
        "八大类最全的来源，也是官方明确指定的补数渠道（国家统计局广东调查总队"
        "三次答复口径一致：分市八大类「由各市通过所属地市《统计年鉴》发布」）。"
        "在线形态不一：Excel 表 / HTML 表 / PDF，逐城适配。"
        "【省年鉴不能替代市年鉴】江苏年鉴 18-9、广东年鉴 10-7 的分市表均只有总数 + 食品烟酒。",
    ),
    Source(
        "survey_team", "调查总队数据发布（分市）",
        "", "国家统计局各调查总队", "法定主动公开", "yes",
        "标注调查总队名称与发布时间", "季度累计 + 年度",
        "住户调查的原始生产方，八类拆分最完整、发布最及时（如北京调查总队按月发布"
        "「八项消费构成」）。部分总队网站按城市分栏（湖南国调网 /dcsj/sjfb/{城市}/），"
        "分栏内多为总数，八类需看分析文章。",
    ),
]


# ---------------------------------------------------------------------------
# 2. 指标定义
# ---------------------------------------------------------------------------
@dataclass
class Metric:
    metric_code: str
    name_zh: str
    name_en: str
    category: str
    unit: str
    direction: str          # higher_better / lower_better / neutral
    cadence: str
    source_id: str
    aggregation: str = ""
    currency: str = ""
    decimals: int = 2
    description: str = ""
    is_public: int = 1              # 是否允许对外输出（合规开关）


METRICS = [
    # ---------------- 房价与楼市景气 ----------------
    Metric("housing.new_idx_yoy", "新建商品住宅价格指数(同比)", "New home price index (YoY)",
           "housing", "index", "neutral", "monthly", "stats70_house",
           "上年同月=100", decimals=1, description=">100 表示同比上涨"),
    Metric("housing.new_idx_mom", "新建商品住宅价格指数(环比)", "New home price index (MoM)",
           "housing", "index", "neutral", "monthly", "stats70_house",
           "上月=100", decimals=1),
    Metric("housing.second_idx_yoy", "二手住宅价格指数(同比)", "Second-hand home price index (YoY)",
           "housing", "index", "neutral", "monthly", "stats70_house",
           "上年同月=100", decimals=1),
    Metric("housing.second_idx_mom", "二手住宅价格指数(环比)", "Second-hand home price index (MoM)",
           "housing", "index", "neutral", "monthly", "stats70_house",
           "上月=100", decimals=1),

    # ---------------- 气候（多年气候平均，窗口随年份滚动） ----------------
    Metric("climate.temp_annual_avg", "年平均气温", "Annual mean temperature",
           "climate", "℃", "neutral", "yearly", "nasa_power",
           "多年窗口内日均温的算术平均", decimals=1),
    Metric("climate.temp_monthly_avg", "月平均气温（气候平均）", "Monthly mean temperature (climatology)",
           "climate", "℃", "neutral", "yearly", "nasa_power",
           "同月跨年算术平均，period 形如 CLIM:2016-2025-01", decimals=1),
    Metric("climate.temp_warmest_month", "最热月平均气温", "Warmest month mean temperature",
           "climate", "℃", "lower_better", "yearly", "nasa_power",
           "月气候平均的最大值", decimals=1),
    Metric("climate.temp_coldest_month", "最冷月平均气温", "Coldest month mean temperature",
           "climate", "℃", "higher_better", "yearly", "nasa_power",
           "月气候平均的最小值", decimals=1),
    Metric("climate.precip_annual_mm", "年降水量", "Annual precipitation",
           "climate", "mm", "neutral", "yearly", "nasa_power",
           "多年窗口内年降水量的均值", decimals=0),
    Metric("climate.precip_days", "年降水日数", "Days with precipitation",
           "climate", "days", "neutral", "yearly", "nasa_power",
           "日降水 >0.1mm 的天数（年均）", decimals=0),
    Metric("climate.hot_days_30c", "年炎热日数", "Annual days ≥30℃",
           "climate", "days", "lower_better", "yearly", "nasa_power",
           "日最高气温 ≥30℃ 的天数（年均）", decimals=0),
    Metric("climate.frost_days_0c", "年霜冻日数", "Annual days ≤0℃",
           "climate", "days", "higher_better", "yearly", "nasa_power",
           "日最低气温 ≤0℃ 的天数（年均）", decimals=0),

    # ---------------- 空气质量 ----------------
    Metric("air.pm25_annual", "PM2.5 年均浓度", "PM2.5 annual mean",
           "air", "μg/m³", "lower_better", "weekly", "openmeteo_air",
           "近12个月日均值再平均（CAMS 模式，绝对值偏高）", decimals=1),
    Metric("air.pm10_annual", "PM10 年均浓度", "PM10 annual mean",
           "air", "μg/m³", "lower_better", "weekly", "openmeteo_air",
           "近12个月日均值再平均（CAMS 模式）", decimals=1),
    Metric("air.pm25_exceed_days", "PM2.5 超标日数", "Days exceeding PM2.5 standard",
           "air", "days", "lower_better", "weekly", "openmeteo_air",
           "日均 >35 μg/m³（中国二级标准）的天数", decimals=0),
    Metric("air.pm25_max_daily", "PM2.5 最高日均值", "Peak daily PM2.5",
           "air", "μg/m³", "lower_better", "weekly", "openmeteo_air", "窗口内最大日均值", decimals=1),

    # ---------------- 生活成本 / 房租 / 薪酬 ----------------
    Metric("cost.meal_inexpensive", "便宜餐厅一餐", "Inexpensive meal",
           "eat", "USD", "lower_better", "quarterly", "numbeo_snapshot",
           "单人简餐时点价", currency="USD"),
    Metric("cost.meal_midrange_2p", "中档餐厅双人餐", "Mid-range restaurant, for 2",
           "eat", "USD", "lower_better", "quarterly", "numbeo_snapshot", currency="USD"),
    Metric("cost.cappuccino", "卡布奇诺一杯", "Cappuccino",
           "eat", "USD", "lower_better", "quarterly", "numbeo_snapshot", currency="USD"),
    Metric("cost.milk_1l", "牛奶 1L", "Milk (1L)",
           "eat", "USD", "lower_better", "quarterly", "numbeo_snapshot", currency="USD"),
    Metric("cost.rice_1kg", "大米 1kg", "Rice (1kg)",
           "eat", "USD", "lower_better", "quarterly", "numbeo_snapshot", currency="USD"),
    Metric("cost.eggs_12", "鸡蛋 12 个", "Eggs (12)",
           "eat", "USD", "lower_better", "quarterly", "numbeo_snapshot", currency="USD"),
    Metric("cost.chicken_1kg", "鸡胸肉 1kg", "Chicken fillets (1kg)",
           "eat", "USD", "lower_better", "quarterly", "numbeo_snapshot", currency="USD"),
    Metric("cost.transport_oneway", "市内公交单程", "One-way local transport ticket",
           "travel", "USD", "lower_better", "quarterly", "numbeo_snapshot", currency="USD",
           description="【已判定不可用·不可对外】上游量级错误（折人民币 ¥13–36）"),
    Metric("cost.transport_monthly", "交通月票", "Monthly transport pass",
           "travel", "USD", "lower_better", "quarterly", "numbeo_snapshot", currency="USD",
           description="【已判定不可用·不可对外】19 城全部低于单程票，逻辑矛盾"),
    Metric("cost.taxi_start", "出租车起步价", "Taxi start fare",
           "travel", "USD", "lower_better", "quarterly", "numbeo_snapshot", currency="USD",
           description="【已判定不可用·不可对外】上游量级错误（折人民币 ¥45–407）"),
    Metric("cost.broadband_monthly", "宽带月费(60Mbps+)", "Broadband monthly fee",
           "daily", "USD", "lower_better", "quarterly", "numbeo_snapshot", currency="USD"),
    Metric("cost.gym_monthly", "健身房月费", "Fitness club monthly fee",
           "daily", "USD", "lower_better", "quarterly", "numbeo_snapshot", currency="USD"),
    Metric("cost.rent_1br_centre", "市中心一居室月租", "1BR rent, city centre",
           "live", "USD", "lower_better", "quarterly", "numbeo_snapshot", currency="USD"),
    Metric("cost.rent_1br_outside", "非中心一居室月租", "1BR rent, outside centre",
           "live", "USD", "lower_better", "quarterly", "numbeo_snapshot", currency="USD"),
    Metric("cost.rent_3br_centre", "市中心三居室月租", "3BR rent, city centre",
           "live", "USD", "lower_better", "quarterly", "numbeo_snapshot", currency="USD"),
    Metric("cost.price_sqm_centre", "市中心购房单价", "Apartment price per m², centre",
           "live", "USD/m²", "neutral", "quarterly", "numbeo_snapshot", currency="USD", decimals=0),
    Metric("cost.salary_net_monthly", "平均税后月薪", "Average monthly net salary",
           "income", "USD", "higher_better", "quarterly", "numbeo_snapshot", currency="USD", decimals=0),
    Metric("cost.rent_to_income", "房租收入比", "Rent-to-income ratio",
           "live", "ratio", "lower_better", "quarterly", "derived",
           "市中心一居室月租 ÷ 平均税后月薪", decimals=3),

    # ---------------- 居民消费支出八大类与可支配收入（官方住户调查） ----------------
    # 这 10 项来自同一个制度：国家统计局《住户收支与生活状况调查方案》。
    # 八大类的定义全国统一（《中国统计年鉴》指标解释：食品烟酒/衣着/居住/生活用品及服务/
    # 交通通信/教育文化娱乐/医疗保健/其他用品及服务），所以**任何城市都应是同一套类目**——
    # 缺某个类，是上游没披露，留空，不推算、不插补、不合并。
    #
    # 为什么不按"城镇/农村"各建一套：合成"全体居民"需要城乡常住人口结构做权重，
    # 权重错一处整列即不可比（见 SOURCE_SURVEY_INCOME.md 第 5 节）。
    # 故只登记"全体居民"一套；采集时若上游只给城乡分列，口径须写入 source_ref
    # 并由展示层标注，绝不静默当作全体居民。
    #
    # period 形如 2025-12（该年全年），不是 12 月单月数据——年度指标用年末期号，
    # 这样 ccd/freshness.py 的 year 判定（期望 = today.year - 1）才能正常工作。
    Metric("spend.total", "居民人均消费支出", "Per-capita consumption expenditure",
           "spend", "CNY", "neutral", "yearly", "stats_bulletin",
           "住户调查口径，含自有住房折算租金", currency="CNY", decimals=0,
           description="八大类之和。回答「这里的人一年花多少钱」，不回答「这里的东西多贵」"),
    Metric("spend.food", "食品烟酒支出", "Food, tobacco & liquor",
           "spend", "CNY", "neutral", "yearly", "stats_bulletin",
           "", currency="CNY", decimals=0),
    Metric("spend.clothing", "衣着支出", "Clothing",
           "spend", "CNY", "neutral", "yearly", "stats_bulletin",
           "", currency="CNY", decimals=0),
    Metric("spend.housing", "居住支出", "Housing & utilities",
           "spend", "CNY", "neutral", "yearly", "stats_bulletin",
           "", currency="CNY", decimals=0,
           description="含房租、水电燃料、物业费，以及自有住房折算租金。"
                       "自有住房业主占比高的城市会被折算租金抬高，属口径本身，不是异常"),
    Metric("spend.household", "生活用品及服务支出", "Household goods & services",
           "spend", "CNY", "neutral", "yearly", "stats_bulletin",
           "", currency="CNY", decimals=0,
           description="家具、家用器具、家纺、日用杂品、个人用品与家庭服务"),
    Metric("spend.transport", "交通通信支出", "Transport & communication",
           "spend", "CNY", "neutral", "yearly", "stats_bulletin",
           "", currency="CNY", decimals=0,
           description="购车/燃油/公共交通/通信费/宽带等，含工具购置，不只是日常票价"),
    Metric("spend.edu_culture", "教育文化娱乐支出", "Education, culture & recreation",
           "spend", "CNY", "neutral", "yearly", "stats_bulletin",
           "", currency="CNY", decimals=0,
           description="含学费与培训费，因此有高校或教育支出习惯强的城市会显著偏高"),
    Metric("spend.health", "医疗保健支出", "Healthcare",
           "spend", "CNY", "neutral", "yearly", "stats_bulletin",
           "", currency="CNY", decimals=0,
           description="含药品、器械与医疗服务。受医保报销政策影响，与「看病贵不贵」不等价"),
    Metric("spend.other", "其他用品及服务支出", "Other goods & services",
           "spend", "CNY", "neutral", "yearly", "stats_bulletin",
           "", currency="CNY", decimals=0,
           description="无法归入前七类的支出，含金银珠宝、旅馆住宿、美容美发等"),
    # 2026-11-25: 归入 spend 组，与城镇口径的 income_urban.disposable 对称。
    # 「居民人均可支配收入」与消费八项同表发布，用户看一座城的收支时两者并列；
    # 放在 income 组会导致前端左栏无该类、导出的 data.json 也不展示。
    Metric("income.disposable", "居民人均可支配收入", "Per-capita disposable income",
           "spend", "CNY", "higher_better", "yearly", "stats_bulletin",
           "", currency="CNY", decimals=0,
           description="住户调查口径，含工资性、经营净、财产净、转移净四项收入。"
                       "官方替代 cost.salary_net_monthly（后者是 Numbeo 众包快照）"),

    # ---- 城镇常住居民口径（独立一套，绝不与「全体居民」混排） ----
    # 2026-10-18 用户拍板「双口径并列」。起因：逐城开年鉴验证发现，万亿级城市的
    # 住户调查由市级调查队独立生产，对外只发「全体居民总量 + 城镇/农村分列」，
    # 八类分项只留在城镇/农村两套表里（武汉/长沙/成都/郑州/辽宁年鉴「全体居民」均 0 次，
    # 而城镇八类 6/6 齐全）。全体居民八类反而是山东系（省年鉴统一编）与小城市的产物。
    #
    # 为什么用独立 metric_code 而不是加 scope 列：口径写在指标本身，任何按
    # spend.* 聚合/排行的地方都不可能误纳城镇行 —— 在数据层而非展示层杜绝混排。
    # 对外：全体居民是主口径（排行榜默认），城镇口径单独成组、单独标注。
    Metric("spend_urban.total", "城镇居民人均消费支出", "Urban per-capita consumption expenditure",
           "spend_urban", "CNY", "neutral", "yearly", "stats_bulletin",
           "城镇常住居民", currency="CNY", decimals=0,
           description="城镇常住居民口径，与「居民人均消费支出」不可混排。八大类之和"),
    Metric("spend_urban.food", "城镇居民食品烟酒支出", "Urban food, tobacco & liquor",
           "spend_urban", "CNY", "neutral", "yearly", "stats_bulletin",
           "城镇常住居民", currency="CNY", decimals=0),
    Metric("spend_urban.clothing", "城镇居民衣着支出", "Urban clothing",
           "spend_urban", "CNY", "neutral", "yearly", "stats_bulletin",
           "城镇常住居民", currency="CNY", decimals=0),
    Metric("spend_urban.housing", "城镇居民居住支出", "Urban housing & utilities",
           "spend_urban", "CNY", "neutral", "yearly", "stats_bulletin",
           "城镇常住居民", currency="CNY", decimals=0,
           description="含房租、水电燃料、物业费与自有住房折算租金"),
    Metric("spend_urban.household", "城镇居民生活用品及服务支出", "Urban household goods & services",
           "spend_urban", "CNY", "neutral", "yearly", "stats_bulletin",
           "城镇常住居民", currency="CNY", decimals=0),
    Metric("spend_urban.transport", "城镇居民交通通信支出", "Urban transport & communication",
           "spend_urban", "CNY", "neutral", "yearly", "stats_bulletin",
           "城镇常住居民", currency="CNY", decimals=0),
    Metric("spend_urban.edu_culture", "城镇居民教育文化娱乐支出", "Urban education, culture & recreation",
           "spend_urban", "CNY", "neutral", "yearly", "stats_bulletin",
           "城镇常住居民", currency="CNY", decimals=0),
    Metric("spend_urban.health", "城镇居民医疗保健支出", "Urban healthcare",
           "spend_urban", "CNY", "neutral", "yearly", "stats_bulletin",
           "城镇常住居民", currency="CNY", decimals=0),
    Metric("spend_urban.other", "城镇居民其他用品及服务支出", "Urban other goods & services",
           "spend_urban", "CNY", "neutral", "yearly", "stats_bulletin",
           "城镇常住居民", currency="CNY", decimals=0),
    Metric("income_urban.disposable", "城镇居民人均可支配收入", "Urban per-capita disposable income",
           "spend_urban", "CNY", "higher_better", "yearly", "stats_bulletin",
           "城镇常住居民", currency="CNY", decimals=0),

    # ---------------- POI ----------------
    Metric("poi.restaurant_count", "餐厅数量", "Restaurants",
           "poi", "count", "higher_better", "quarterly", "osm_overpass", decimals=0),
    Metric("poi.cafe_count", "咖啡馆数量", "Cafés",
           "poi", "count", "higher_better", "quarterly", "osm_overpass", decimals=0),
    Metric("poi.fastfood_count", "快餐店数量", "Fast food outlets",
           "poi", "count", "neutral", "quarterly", "osm_overpass", decimals=0),
    Metric("poi.hotel_count", "酒店数量", "Hotels",
           "poi", "count", "higher_better", "quarterly", "osm_overpass", decimals=0),
    Metric("poi.attraction_count", "景点数量", "Attractions",
           "poi", "count", "higher_better", "quarterly", "osm_overpass", decimals=0),
    Metric("poi.museum_count", "博物馆数量", "Museums",
           "poi", "count", "higher_better", "quarterly", "osm_overpass", decimals=0),
    Metric("poi.marketplace_count", "市场数量", "Marketplaces",
           "poi", "count", "neutral", "quarterly", "osm_overpass", decimals=0),

    # ---------------- 区位与空间关系（派生计算，无外部依赖） ----------------
    Metric("geo.dist_to_nearest_tier1_km", "到最近一线城市距离", "Distance to nearest tier-1 city",
           "geo", "km", "neutral", "static", "derived",
           "基于城市中心点大圆距离计算", decimals=0,
           description="反映医疗/国际交通/商务资源的就近可达性"),
    Metric("geo.cities_within_300km", "300km 内城市数", "Cities within 300 km",
           "geo", "count", "higher_better", "static", "derived",
           "城市群密度代理指标", decimals=0,
           description="【仅在 --scope all 下有效】按当前城市集合计算；"
                       "20 城样本内会严重低估（成都仅算出 1 城），不可用于横向比较"),
    Metric("geo.cities_within_800km", "800km 内城市数", "Cities within 800 km",
           "geo", "count", "higher_better", "static", "derived", decimals=0,
           description="【仅在 --scope all 下有效】同 300km 口径，样本内计算会严重低估"),
]

# ---------------------------------------------------------------------------
# v1.1 计划维度（已在调研中确认可行，尚未纳入 v1 采集）
# ---------------------------------------------------------------------------
PLANNED_METRICS_V11 = [
    # 铁路通达性：数据源可用，但需用完整车次站点明细（train_detail_YYYYMMDD.json，
    # 单文件约 36MB，含 10810 个车次的完整经停站序列），再由站名映射到城市。
    # train_list 文件仅为部分 OD 抽样，不能用于"直达城市数"口径。
    ("rail.station_trains",     "车站列车数",     "rail", "count", "cr12306"),
    ("rail.highspeed_trains",   "高铁/动车车次数", "rail", "count", "cr12306"),
    ("rail.dest_cities_direct", "直达城市数",     "rail", "count", "cr12306"),
    # 城市级薪酬：地方公共数据开放平台（成都/山东/雅安等，无条件开放 + 免费 API），
    # 需逐城适配解析器；国家统计局工资口径只到"全国+行业+区域"，不分城市。
    ("salary.avg_wage_urban",   "城镇单位平均工资", "salary", "CNY/年", "local_opendata"),
]

METRIC_BY_CODE = {m.metric_code: m for m in METRICS}


# ---------------------------------------------------------------------------
# 3. 采集任务
# ---------------------------------------------------------------------------
@dataclass
class Job:
    code: str
    title: str
    cadence: str
    source_id: str
    needs_geo: bool = True          # 是否需要城市经纬度
    needs_osm: bool = False         # 是否需要 OSM 区域名
    # 期号新鲜度判定的口径，见 ccd/freshness.py。
    # 只有"期号由上游给定"的数据集才填；留空 = 不启用期号判定（照常按时间抓）。
    period_kind: str = ""
    period_grace: int = 0           # 允许滞后几期仍算新鲜，单位随 period_kind
    params: dict = field(default_factory=dict)


JOBS = [
    Job("admin",     "城市主表（行政区划）",   "static",    "modood_admin",     needs_geo=False),
    # 统计局月度数据：上月数据此刻最可能已发布，期号追到上月即可停手
    Job("housing",   "房价景气度",             "monthly",   "stats70_house",    needs_geo=False,
        period_kind="month"),
    # 年度窗口（CLIM:2016-2025-12）：追到上一年即最新
    Job("climate",   "气候（气温与降水）",     "yearly",    "nasa_power",
        period_kind="year"),
    # 滚动 12 月窗口（R12M:YYYY-MM-DD）：窗口末端应到当天，容忍 7 天上游延迟
    Job("air",       "空气质量",               "weekly",    "openmeteo_air",
        period_kind="window_end", period_grace=7),
    # 快照不定期更新，上游不给"下一期何时"，无法做期号判定
    Job("cost",      "生活成本/房租/薪酬",     "quarterly", "numbeo_snapshot",  needs_geo=False),
    # period 是写库时的日期（SNAP:当日），自指，绝不能用于期号判定
    Job("poi",       "餐饮住宿景点 POI",       "quarterly", "osm_overpass",     needs_osm=True,
        params={"tags": "见 collectors/poi.py", "min_gap_seconds": 12}),
    Job("proximity", "区位与空间关系（派生）", "static",    "derived"),
]

JOB_BY_CODE = {j.code: j for j in JOBS}
