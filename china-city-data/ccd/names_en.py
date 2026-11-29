#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
中英双语所需的名称映射 —— 城市、省份、大区、城市等级。

设计取舍
--------
* 城市英文名**不是**简单拼音。中国地名的官方罗马化并不等于汉语拼音：
  乌鲁木齐是 Urumqi 不是 Wulumuqi，拉萨是 Lhasa 不是 Lasa，
  喀什是 Kashgar 不是 Kashi。这些只能靠人工表覆盖（`CITY_FIX`），
  其余用拼音自动生成，避免为 300 多个地名逐个手写。
* 拼音生成不是 `.title()`：多音节词里后一音节以 a/o/e 开头时要加隔音符号，
  否则 Xi'an 会变成 Xian（与"先天/咸"混淆）、Tai'an 变成 Taian。
  GB/T 28039 就是这个规则。
* 城市名上游已剥掉「市/自治州/地区/盟」等通名，也剥掉了民族限定语，
  所以这里只需处理剩余部分的转写。
* 省份英文名与城市不同源：省名需要完整形式（"Inner Mongolia" 而非 "Neimenggu"）。

用于：
  - export_web.py 导出前端所需的 name_en
  - 数据仓库 city.name_en 列回填（卖 API 时同样需要英文名）
"""
from pypinyin import Style, lazy_pinyin

# ---------------------------------------------------------------- 城市修正表
# 只列"拼音转写会错"或"官方罗马化与拼音不同"的地名。
# 其余两字地名（北京→Beijing、桂林→Guilin）拼音即正确，不在此表中。
CITY_FIX = {
    # —— 内蒙古：蒙古语地名，官方罗马化为蒙语转写 ——
    "呼和浩特": "Hohhot",      # 非 Huhehaote
    "鄂尔多斯": "Ordos",        # 非 Eerduosi
    "呼伦贝尔": "Hulunbuir",
    "巴彦淖尔": "Bayannur",
    "乌兰察布": "Ulanqab",
    "锡林郭勒": "Xilingol",
    "阿拉善": "Alxa",
    "兴安": "Hinggan",          # 兴安盟，非 Xing'an
    # —— 黑龙江 ——
    "哈尔滨": "Harbin",
    "齐齐哈尔": "Qiqihar",
    "大兴安岭": "Daxing'anling",
    # —— 吉林 ——
    "延边朝鲜族": "Yanbian",
    # —— 新疆：维吾尔语地名 ——
    "乌鲁木齐": "Urumqi",
    "克拉玛依": "Karamay",
    "吐鲁番": "Turpan",
    "昌吉回族": "Changji",
    "博尔塔拉蒙古": "Bortala",
    "巴音郭楞蒙古": "Bayingolin",
    "阿克苏": "Aksu",
    "克孜勒苏柯尔克孜": "Kizilsu",
    "喀什": "Kashgar",          # 非 Kashi
    "和田": "Hotan",            # 非 Hetian
    "伊犁哈萨克": "Ili",         # 非 Yili
    "阿勒泰": "Altay",
    # —— 西藏 ——
    "拉萨": "Lhasa",
    "日喀则": "Shigatse",
    "昌都": "Qamdo",
    "林芝": "Nyingchi",
    "那曲": "Nagqu",
    "阿里": "Ngari",
    # —— 青海：藏族州县 ——
    "海北藏族": "Haibei",
    "黄南藏族": "Huangnan",
    "海南藏族": "Hainan",
    "果洛藏族": "Golog",        # 非 Guoluo
    "玉树藏族": "Yushu",
    "海西蒙古族藏族": "Haixi",
    # —— 四川 ——
    "阿坝藏族羌族": "Aba",
    "甘孜藏族": "Ganzi",
    # —— 云南 ——
    "西双版纳傣族": "Xishuangbanna",
    # —— 贵州 ——
    "黔西南布依族苗族": "Qianxinan",
    "黔东南苗族侗族": "Qiandongnan",
    "黔南布依族苗族": "Qiannan",
    # —— 湖南 / 湖北 ——
    "湘西土家族苗族": "Xiangxi",
    "恩施土家族苗族": "Enshi",
    # —— 甘肃 ——
    "临夏回族": "Linxia",
    "甘南藏族": "Gannan",
    # —— 多音字纠错（拼音引擎会读错，必须人工指定）——
    "漯河": "Luohe",            # 引擎读成 Tahe（"漯"另有 luò/tà 两读）
    "长治": "Changzhi",         # 引擎读成 Zhangzhi（"长"读 cháng）
    "吕梁": "Lüliang",          # Lü 不能写成 Lv
}

# ---------------------------------------------------------------- 省份
PROVINCE_EN = {
    "北京市": "Beijing",
    "天津市": "Tianjin",
    "上海市": "Shanghai",
    "重庆市": "Chongqing",
    "河北省": "Hebei",
    "山西省": "Shanxi",
    "辽宁省": "Liaoning",
    "吉林省": "Jilin",
    "黑龙江省": "Heilongjiang",
    "江苏省": "Jiangsu",
    "浙江省": "Zhejiang",
    "安徽省": "Anhui",
    "福建省": "Fujian",
    "江西省": "Jiangxi",
    "山东省": "Shandong",
    "河南省": "Henan",
    "湖北省": "Hubei",
    "湖南省": "Hunan",
    "广东省": "Guangdong",
    "海南省": "Hainan",
    "四川省": "Sichuan",
    "贵州省": "Guizhou",
    "云南省": "Yunnan",
    "陕西省": "Shaanxi",        # 与山西 Shanxi 必须区分
    "甘肃省": "Gansu",
    "青海省": "Qinghai",
    "台湾省": "Taiwan",
    "内蒙古自治区": "Inner Mongolia",
    "广西壮族自治区": "Guangxi",
    "西藏自治区": "Tibet",
    "宁夏回族自治区": "Ningxia",
    "新疆维吾尔自治区": "Xinjiang",
    "香港特别行政区": "Hong Kong",
    "澳门特别行政区": "Macao",
}

REGION_EN = {
    "华北": "North China",
    "华东": "East China",
    "华中": "Central China",
    "华南": "South China",
    "西南": "Southwest China",
    "西北": "Northwest China",
    "东北": "Northeast China",
}

TIER_EN = {
    "一线": "Tier 1",
    "新一线": "New Tier 1",
    "二线": "Tier 2",
    "三线": "Tier 3",
    "四线": "Tier 4",
    "五线": "Tier 5",
    "": "—",
}

# 英文产品层不用"Tier N"这种内部代号，用海外用户能秒懂的说法。
# 注意 Tier 1 = 一线且仅 4 城；"New Tier 1" 直译会让外国人误以为是"新晋一线"，
# 故对外一律走 TIER_EN_PLAIN（详见数据说明页的 tier 条目）。
TIER_EN_PLAIN = {
    "一线": "Megacity",
    "新一线": "Major city",
    "二线": "Large city",
    "三线": "Mid-size city",
    "四线": "Small city",
    "五线": "County-level hub",
    "": "—",
}


# 民族限定语：上游"XX彝族自治州"砍掉了"自治州"，留下"凉山彝族"这种残形。
# 英文名不能带 "-yizu" 尾巴（Liangshanyizu 读不出来），必须剥掉。
# 长词在前，避免「土家族」被「家族」类短词误伤。
ETHN_SUFFIX = [
    "土家族", "布依族", "朝鲜族", "景颇族", "傈僳族", "哈尼族", "仡佬族",
    "柯尔克孜族", "哈萨克族", "维吾尔族", "蒙古族",
    "柯尔克孜", "哈萨克", "维吾尔", "蒙古",      # 上游砍「族」后的裸词
    "彝族", "苗族", "侗族", "壮族", "傣族", "白族", "藏族", "羌族",
    "回族", "瑶族", "黎族", "畲族", "水族",
]


def strip_ethn(name: str) -> str:
    """剥掉结尾的民族限定语，可连续多层（红河哈尼族彝族 → 红河）。"""
    s = name
    for _ in range(4):
        hit = next((e for e in ETHN_SUFFIX if s.endswith(e) and len(s) > len(e)), None)
        if not hit:
            break
        s = s[: -len(hit)]
    return s or name


def pinyin_name(name: str) -> str:
    """汉字串 → 规范拼音地名（含隔音符号与正确的词首大写）。"""
    syllables = lazy_pinyin(name, style=Style.NORMAL)
    out = ""
    for i, s in enumerate(syllables):
        s = s.lower()
        if i == 0:
            out += s
        elif s[:1] in ("a", "o", "e"):
            out += "'" + s          # 隔音符号：Xi'an / Tai'an / Lu'an
        else:
            out += s
    if not out:
        return name
    return out[0].upper() + out[1:]


def city_en(name: str) -> str:
    """城市中文名 → 英文名（人工表优先，其次剥民族语后拼音）。"""
    if name in CITY_FIX:
        return CITY_FIX[name]
    return pinyin_name(strip_ethn(name))


def province_en(name: str) -> str:
    if name in PROVINCE_EN:
        return PROVINCE_EN[name]
    # 兜底：去掉通名后按拼音
    for suf in ("维吾尔自治区", "壮族自治区", "回族自治区", "自治区", "特别行政区", "省", "市"):
        if name.endswith(suf):
            return pinyin_name(name[: -len(suf)])
    return pinyin_name(name)


def backfill(conn) -> int:
    """给 city 表补 name_en / province_en 两列并回填（幂等）。"""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(city)")}
    for col in ("name_en", "province_en"):
        if col not in cols:
            conn.execute(f"ALTER TABLE city ADD COLUMN {col} TEXT")
    rows = conn.execute("SELECT city_code, name, province_name FROM city").fetchall()
    n = 0
    for code, name, prov in rows:
        conn.execute(
            "UPDATE city SET name_en=?, province_en=? WHERE city_code=?",
            (city_en(name), province_en(prov), code))
        n += 1
    conn.commit()
    return n
