# -*- coding: utf-8 -*-
"""
城市维表构建。

scope:
  seed —— 内置的入境游高频目的地 20 城（坐标与 OSM 名称已实测校准）
  all  —— 全国地级市（区划表导入 + Open-Meteo 地理编码补坐标）
"""
import json
import os
import time

from . import config, net, tiers
from .models import CityIn

# ---------------------------------------------------------------------------
# 省级行政区名称（省级代码 -> 名称 / 大区）
# ---------------------------------------------------------------------------
PROVINCE = {
    "11": "北京市", "12": "天津市", "13": "河北省", "14": "山西省", "15": "内蒙古自治区",
    "21": "辽宁省", "22": "吉林省", "23": "黑龙江省", "31": "上海市", "32": "江苏省",
    "33": "浙江省", "34": "安徽省", "35": "福建省", "36": "江西省", "37": "山东省",
    "41": "河南省", "42": "湖北省", "43": "湖南省", "44": "广东省", "45": "广西壮族自治区",
    "46": "海南省", "50": "重庆市", "51": "四川省", "52": "贵州省", "53": "云南省",
    "54": "西藏自治区", "61": "陕西省", "62": "甘肃省", "63": "青海省",
    "64": "宁夏回族自治区", "65": "新疆维吾尔自治区",
}

REGION = {
    "华北": ["11", "12", "13", "14", "15"],
    "东北": ["21", "22", "23"],
    "华东": ["31", "32", "33", "34", "35", "36", "37"],
    "华中": ["41", "42", "43"],
    "华南": ["44", "45", "46"],
    "西南": ["50", "51", "52", "53", "54"],
    "西北": ["61", "62", "63", "64", "65"],
}
REGION_OF = {p: r for r, ps in REGION.items() for p in ps}

MUNICIPALITIES = {"1101", "1201", "3101", "5001"}

ADMIN_SRC = [
    # jsDelivr CDN 优先：raw.githubusercontent.com 会间歇性整体超时（实测 25s 无响应）
    "https://cdn.jsdelivr.net/gh/modood/"
    "Administrative-divisions-of-China@master/dist/cities.json",
    "https://raw.githubusercontent.com/modood/"
    "Administrative-divisions-of-China/master/dist/cities.json",
]

# ---------------------------------------------------------------------------
# seed：入境游高频目的地，覆盖 7 大区 × 价格梯度，坐标经实测校准
#   name, adcode4, lat, lon, osm_name, osm_admin_level, tier
# ---------------------------------------------------------------------------
SEED = [
    ("北京",   "1101", 39.9042, 116.4074, "北京市", "4", "一线"),
    ("上海",   "3101", 31.2304, 121.4737, "上海市", "4", "一线"),
    ("广州",   "4401", 23.1291, 113.2644, "广州市", "5", "一线"),
    ("深圳",   "4403", 22.5431, 114.0579, "深圳市", "5", "一线"),
    ("成都",   "5101", 30.5728, 104.0668, "成都市", "5", "新一线"),
    ("重庆",   "5001", 29.5630, 106.5516, "重庆市", "4", "新一线"),
    ("西安",   "6101", 34.3416, 108.9398, "西安市", "5", "新一线"),
    ("杭州",   "3301", 30.2741, 120.1551, "杭州市", "5", "新一线"),
    ("南京",   "3201", 32.0603, 118.7969, "南京市", "5", "新一线"),
    ("苏州",   "3205", 31.2989, 120.5853, "苏州市", "5", "新一线"),
    ("武汉",   "4201", 30.5928, 114.3055, "武汉市", "5", "新一线"),
    ("长沙",   "4301", 28.2282, 112.9388, "长沙市", "5", "新一线"),
    ("昆明",   "5301", 24.8801, 102.8329, "昆明市", "5", "二线"),
    ("厦门",   "3502", 24.4798, 118.0894, "厦门市", "5", "二线"),
    ("青岛",   "3702", 36.0671, 120.3826, "青岛市", "5", "二线"),
    ("天津",   "1201", 39.3434, 117.3616, "天津市", "4", "二线"),
    ("郑州",   "4101", 34.7466, 113.6254, "郑州市", "5", "新一线"),
    ("哈尔滨", "2301", 45.8038, 126.5349, "哈尔滨市", "5", "二线"),
    ("三亚",   "4602", 18.2528, 109.5119, "三亚市", "5", "三线"),
    ("桂林",   "4503", 25.2736, 110.2900, "桂林市", "5", "三线"),
]

# 已测定的城市层级（用于全量模式给重点城市打标）
TIER_HINT = {n: t for n, _, _, _, _, _, t in SEED}

# 全量模式下这 20 城的已校准坐标必须原样沿用：
#   * 地理编码返回的是"行政区几何中心/地名点"，不如人工校准的市中心准
#   * 直辖市的 osm_admin_level 若被改写会让 Overpass area 查询失配（北京是 4 不是 5）
# 若不保护，admin 采集器会在全量初始化时把 seed_calibrated 静默降级为 openmeteo_geo。
SEED_BY_NAME = {n: (a, lat, lon, on, ol, t) for n, a, lat, lon, on, ol, t in SEED}

# 英文名（面向海外用户的产品层需要；同时用于对接英文数据源）
EN_NAME = {
    "北京": "Beijing", "上海": "Shanghai", "广州": "Guangzhou", "深圳": "Shenzhen",
    "成都": "Chengdu", "重庆": "Chongqing", "西安": "Xi'an", "杭州": "Hangzhou",
    "南京": "Nanjing", "苏州": "Suzhou", "武汉": "Wuhan", "长沙": "Changsha",
    "昆明": "Kunming", "厦门": "Xiamen", "青岛": "Qingdao", "天津": "Tianjin",
    "郑州": "Zhengzhou", "哈尔滨": "Harbin", "三亚": "Sanya", "桂林": "Guilin",
}
EN2CN = {v: k for k, v in EN_NAME.items()}


def _mk(ad4, name, lat, lon, osm_name, osm_level, tier):
    prov_code = ad4[:2]
    prov_name = PROVINCE.get(prov_code, "")
    is_mun = ad4 in MUNICIPALITIES
    full = prov_name if is_mun else (name + "市" if not name.endswith("市") else name)
    return CityIn(
        city_code=ad4 + "00", name=name, full_name=full,
        province_code=prov_code, province_name=prov_name,
        region=REGION_OF.get(prov_code, ""),
        # 官方 2025 分级优先；SEED 里手写的 tier 只是没被官方收录时的兜底
        tier=tiers.tier_of(name) or tier or "",
        lat=lat, lon=lon, geo_source="seed_calibrated",
        osm_name=osm_name, osm_admin_level=osm_level,
        is_municipality=1 if is_mun else 0,
    )


def seed_cities():
    return [_mk(a, n, lat, lon, on, ol, t) for n, a, lat, lon, on, ol, t in SEED]


# ---------------------------------------------------------------------------
# 全量：区划表 + 地理编码
# ---------------------------------------------------------------------------
def fetch_admin_table():
    """拉取全国地级市列表（多源回退 + 本地缓存），返回 [{code,name,provinceCode}]。"""
    config.ensure_dirs()
    cache = os.path.join(config.RAW_DIR, "admin_cities.json")
    last = None
    for url in ADMIN_SRC:
        try:
            raw = net.get(url, timeout=45).content
            break
        except Exception as e:                       # noqa: BLE001
            last = e
            continue
    else:
        # 全部源不可用时退回本地缓存（区划表是慢变数据，旧快照仍可用）
        if os.path.exists(cache):
            print(f"  ! 区划表在线获取失败，改用本地缓存（{type(last).__name__}）")
            with open(cache, encoding="utf-8") as f:
                return json.load(f)
        raise last
    net.snapshot("admin_cities", raw)
    with open(cache, "wb") as f:
        f.write(raw)
    return json.loads(raw.decode("utf-8"))


def geocode(name, province_name=""):
    """用 Open-Meteo Geocoding 解析城市中心坐标。

    ⚠️ 实测（2026-10-17）：该接口**不支持汉字检索**——`name=沈阳市` 返回 0 条，
    `name=Shenyang` 才有结果。此函数仅作为英文名 / 拼音输入时的兜底，
    中文名一律走 overpass_centers()。
    """
    r = net.get_json(
        "https://geocoding-api.open-meteo.com/v1/search",
        params={"name": name, "count": 5, "language": "zh", "format": "json"},
        min_interval=config.GEOCODE_GAP,
    )
    for hit in (r.get("results") or []):
        if hit.get("country") != "中国":
            continue
        if province_name and hit.get("admin1") and province_name[:2] not in hit["admin1"]:
            # 同名城市优先匹配同省
            continue
        return round(hit["latitude"], 4), round(hit["longitude"], 4), "openmeteo_geo"
    for hit in (r.get("results") or []):
        if hit.get("country") == "中国":
            return round(hit["latitude"], 4), round(hit["longitude"], 4), "openmeteo_geo"
    return None, None, None


# ---------------------------------------------------------------------------
# 坐标主来源：Overpass 行政区 relation 的中心点
# ---------------------------------------------------------------------------
OVERPASS_ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
]
GEO_BATCH = 55          # 单条查询里塞多少个城市名（正则长度与响应体积的折中）


def _overpass_bbox(names, want_lv):
    """批量取行政区 relation 的 bbox 中心，返回 {名: (lat, lon, 跨度是否异常)}。

    三个必须处理的坑：
      * 内蒙古/新疆的 name 后跟蒙古文（"阿拉善盟 ᠠᠯᠠᠱᠠ ᠠᠶᠢᠮᠠᠭ"），
        故正则只做**前缀锚定**、不做尾部锚定
      * 同前缀会命中下级区县（"阿拉善左旗"），必须按 admin_level 择优
      * **OSM 中国区部分市界数据是错的**（实测拉萨市 bounds 北界到 36.34°N，
        把青海地盘算进去了），bbox 中心因此偏移数百公里 —— 故标记可疑、降级使用
    """
    pat = "^(" + "|".join(sorted(set(names), key=len, reverse=True)) + ")"
    q = ('[out:json][timeout:180];'
         'relation["admin_level"~"^(4|5|6)"]["name"~"' + pat + '"];'
         'out tags bb;')
    got = {}
    for ep in OVERPASS_ENDPOINTS:
        try:
            r = net.post(ep, data={"data": q}, timeout=240)
            els = r.json().get("elements", [])
        except Exception:                            # noqa: BLE001
            continue
        for e in els:
            t, b = e.get("tags", {}), e.get("bounds") or {}
            nm, lv = t.get("name", ""), t.get("admin_level", "")
            if not b:
                continue
            # 用 bounds 自己算中心：`out center bb` 两者互斥，同时写会丢 center
            lat = round((b["minlat"] + b["maxlat"]) / 2, 4)
            lon = round((b["minlon"] + b["maxlon"]) / 2, 4)
            hit = next((n for n in names if nm.startswith(n)), None)
            if not hit:
                continue
            score = (nm == hit) * 2 + (lv == want_lv[hit])
            susp = (b["maxlat"] - b["minlat"]) > 2.5 or (b["maxlon"] - b["minlon"]) > 3.0
            if hit not in got or score > got[hit][0]:
                got[hit] = (score, lat, lon, susp)
        break
    return {k: (v[1], v[2], v[3]) for k, v in got.items()}


def _overpass_member_nodes(names):
    """取 relation 成员里**节点**的 (父城市名, role, node_ref)。

    只取 body（成员 id + role），不含几何 —— 数据量小；
    坐标另用 node(id:...) 批量取，两步都比 `out geom` 或 `node(r.r)` 轻得多
    （实测后者对阿拉善盟这类超大 relation 会直接把进程拖死）。
    """
    pat = "^(" + "|".join(sorted(set(names), key=len, reverse=True)) + ")"
    q = ('[out:json][timeout:180];'
         'relation["admin_level"~"^(4|5)"]["name"~"' + pat + '"];'
         'out body;')
    pairs = []
    for ep in OVERPASS_ENDPOINTS:
        try:
            r = net.post(ep, data={"data": q}, timeout=240)
            els = r.json().get("elements", [])
        except Exception:                            # noqa: BLE001
            continue
        for e in els:
            if e.get("type") != "relation":
                continue
            nm = e.get("tags", {}).get("name", "")
            hit = next((n for n in names if nm.startswith(n)), None)
            if not hit:
                continue
            for m in e.get("members", []):
                if m.get("type") == "node":
                    pairs.append((hit, m.get("role", ""), m["ref"]))
        break
    return pairs


def _node_coords(ids):
    """node(id:...) 批量取坐标（每批 400 个，避免 URL 过长）。"""
    out = {}
    ids = list(dict.fromkeys(ids))
    for i in range(0, len(ids), 400):
        chunk = ids[i:i + 400]
        q = '[out:json][timeout:120];node(id:' + ",".join(map(str, chunk)) + ');out;'
        for ep in OVERPASS_ENDPOINTS:
            try:
                r = net.post(ep, data={"data": q}, timeout=180)
                for e in r.json().get("elements", []):
                    if "lat" in e:
                        out[e["id"]] = (round(e["lat"], 4), round(e["lon"], 4))
                break
            except Exception:                        # noqa: BLE001
                continue
        time.sleep(1)
    return out


# 驻地角色优先级：政府驻地 > 标注点 > 其他
_ROLE_RANK = {"admin_centre": 0, "label": 1, "": 2}


def overpass_centers(names, verbose=True):
    """批量解析中文城市名 -> 代表点坐标。

    取值优先级（依次降级）：
      1. relation 的 admin_centre 成员（政府驻地）—— 精度最高
      2. label 成员 / 其他节点成员
      3. bbox 中心 —— 仅在完全没有节点成员时兜底（市界错误时会偏）
    """
    want = sorted(names.items())
    bbox, pairs = {}, []
    for i in range(0, len(want), GEO_BATCH):
        chunk = want[i:i + GEO_BATCH]
        cl = [n for n, _ in chunk]
        bbox.update({k: (v[0], v[1]) for k, v in _overpass_bbox(cl, dict(chunk)).items()})
        pairs.extend(_overpass_member_nodes(cl))
        if verbose:
            print(f"    坐标批次 {i // GEO_BATCH + 1}: bbox {len(bbox)} 累计"
                  f" · 节点成员 {len(pairs)} 累计")
        if i + GEO_BATCH < len(want):
            time.sleep(2)

    coords = _node_coords([p[2] for p in pairs])
    best = {}
    for city, role, ref in pairs:
        if ref not in coords:
            continue
        rank = _ROLE_RANK.get(role, 3)
        if city not in best or rank < best[city][0]:
            best[city] = (rank, coords[ref])

    result, n_seat, n_bbox = {}, 0, 0
    for k, v in bbox.items():
        if k in best:
            result[k] = best[k][1]
            n_seat += 1
        else:
            result[k] = v
            n_bbox += 1
    for k, (_, v) in best.items():
        result.setdefault(k, v)
    if verbose:
        print(f"    坐标来源：relation 成员 {n_seat} 城 · 仅 bbox 中心 {n_bbox} 城")
    return result


def all_cities(verbose=True, limit=None):
    """构建全国地级市维表。

    坐标来源优先级：seed 人工校准 > 本地缓存 > Overpass 行政区中心点。
    坐标是"城市代表点"，用于气候/空气网格查询与地图打点，不需要门牌级精度；
    bbox 中心相对市中心的偏差通常 10–30km，对上述用途无影响。
    """
    table = fetch_admin_table()
    cache_path = os.path.join(config.RAW_DIR, "geocode_cache.json")
    gcache = {}
    if os.path.exists(cache_path):
        with open(cache_path, encoding="utf-8") as f:
            gcache = json.load(f)

    # ---- 第一遍：构造骨架，收集缺坐标的 ----
    out, pending = [], {}
    for row in table:
        code, name, pc = row["code"], row["name"], row["provinceCode"]
        if "县级行政区划" in name:
            continue                      # 省直辖县级行政区划，不是地级市
        if name in ("市辖区", "县"):
            # 直辖市下的"市辖区"/"县"是分组占位，不是独立城市。
            # 无条件跳过：全国没有一个地级市叫"县"。（曾因只判 MUNICIPALITIES 而漏进来一条
            # city_code=500200 name="县" 的空壳记录，污染了城市总数 337→338）
            continue
        is_mun = code in MUNICIPALITIES
        prov = PROVINCE.get(pc, "")
        std_name = prov.replace("市", "").replace("自治区", "") if is_mun else \
            name.replace("市", "").replace("地区", "").replace("自治州", "").replace("盟", "")
        osm_name = prov if is_mun else name
        osm_level = "4" if is_mun else "5"
        tier = tiers.tier_of(std_name) or TIER_HINT.get(std_name, "")
        lat = lon = None
        gsrc = None

        # seed 覆盖的城市：沿用人工校准坐标与 OSM 层级，不做解析
        seed_hit = SEED_BY_NAME.get(std_name)
        if seed_hit:
            _, lat, lon, osm_name, osm_level, _seed_tier = seed_hit
            tier = tiers.tier_of(std_name) or _seed_tier or ""
            gsrc = "seed_calibrated"
        else:
            cached = gcache.get(code) or [None, None, None]
            if cached[0] is not None:
                lat, lon, gsrc = cached[0], cached[1], cached[2] or "overpass_center"
            else:
                pending[osm_name] = osm_level

        out.append(CityIn(
            city_code=code + "00", name=std_name,
            full_name=prov if is_mun else name,
            province_code=pc, province_name=prov,
            region=REGION_OF.get(pc, ""), tier=tier,
            lat=lat, lon=lon, geo_source=gsrc,
            osm_name=osm_name, osm_admin_level=osm_level,
            is_municipality=1 if is_mun else 0,
        ))
        if limit and len(out) >= limit:
            break

    # ---- 第二遍：批量解析缺失坐标，回填骨架并写缓存 ----
    resolved = 0
    if pending:
        if verbose:
            print(f"  待解析坐标 {len(pending)} 城（Overpass 行政区中心点，分批查询）")
        centers = overpass_centers(pending, verbose=verbose)
        for c in out:
            if c.lat is not None or c.osm_name not in centers:
                continue
            c.lat, c.lon = centers[c.osm_name]
            c.geo_source = "overpass_center"
            gcache[c.city_code[:4]] = [c.lat, c.lon, "overpass_center"]
            resolved += 1

    with open(cache_path, "w", encoding="utf-8") as f:
        json.dump(gcache, f, ensure_ascii=False, indent=1)
    if verbose:
        missing = [f"{c.name}({c.city_code})" for c in out if c.lat is None]
        print(f"  全国地级市 {len(out)} 个（本次新解析 {resolved} 个）· "
              f"有坐标 {len(out) - len(missing)} 个")
        if missing:
            print(f"  ! 坐标未解析 {len(missing)} 个 -> {', '.join(missing[:10])}")
    return out


def build(scope, verbose=True):
    if scope == "seed":
        return seed_cities()
    if scope == "all":
        return all_cities(verbose=verbose)
    raise ValueError(f"未知 scope: {scope}")
