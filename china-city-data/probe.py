#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
数据源健康探针
==============
回答一个运维问题：**数据源挂了，你怎么第一时间知道？**

采集脚本只在"跑到那一维度"时才暴露问题——如果调度里某个维度两个月没到期，
源挂了两个月你也不会发现。本脚本独立于采集流程，每次只发**最小代价的探针请求**
（不下载全量、不落库），快速判断 9 个源是否仍可用。

用法：
  python probe.py                 # 探测全部源
  python probe.py --critical      # 只探关键源（挂了会影响对外交付）
  python probe.py --json          # 机器可读输出（供监控系统消费）

退出码：0=全部正常，1=有非关键源异常，2=有关键源异常（应告警）

判据不是"HTTP 200 就算活"，而是**"能否取回结构正确的样例数据"**——
很多源返回 200 但内容是验证页或空壳（本次调研中已实测遇到）。
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from ccd import net                                            # noqa: E402

UA = {"User-Agent": "ChinaCityData/0.1 (source health probe)"}

# 关键源：挂掉会直接影响对外交付，需告警
CRITICAL = {"stats70_house", "openmeteo_air", "numbeo_snapshot", "modood_admin"}


def _nasa_power():
    """NASA POWER 气候：取 3 天日值，验证返回结构与缺测值。

    ⚠️ 缺测值是 -999 而不是 null，探针必须显式排除，否则"全是 -999"也会被判正常。
    """
    r = net.get_json(
        "https://power.larc.nasa.gov/api/temporal/daily/point",
        params={"parameters": "T2M,T2M_MAX", "community": "RE",
                "latitude": 30.66, "longitude": 104.07,
                "start": "20250101", "end": "20250103", "format": "JSON"},
        timeout=60, headers=UA)
    p = r["properties"]["parameter"]
    vals = [v for v in p["T2M"].values() if v is not None and v > -900]
    assert vals, "T2M 全为缺测(-999)"
    return f"{len(vals)} 天日值"


def _om_air():
    """Open-Meteo 空气质量：取 6 小时 PM2.5。"""
    r = net.get_json("https://air-quality-api.open-meteo.com/v1/air-quality", params={
        "latitude": 30.66, "longitude": 104.07,
        "hourly": "pm2_5", "forecast_days": 1,
    }, timeout=40, headers=UA)
    assert r["hourly"]["time"], "hourly.time 为空"
    return f"{len(r['hourly']['time'])} 小时样本"


def _om_geo():
    """Open-Meteo 地理编码：用中文城市名验证（这是全量模式的前提）。"""
    r = net.get_json("https://geocoding-api.open-meteo.com/v1/search", params={
        "name": "成都", "count": 1, "language": "zh",
    }, timeout=30, headers=UA)
    res = r.get("results") or []
    assert res, "中文城市名无命中 —— 全量模式将失败"
    return f"成都 -> {res[0]['latitude']:.3f},{res[0]['longitude']:.3f}"


def _admin():
    """行政区划：验证仍是 JSON 数组且含 adcode。"""
    r = net.get_json("https://raw.githubusercontent.com/modood/"
                     "Administrative-divisions-of-China/master/dist/cities.json",
                     timeout=40, headers=UA)
    assert isinstance(r, list) and len(r) > 300, f"条数异常: {len(r) if isinstance(r, list) else '非数组'}"
    return f"{len(r)} 个地级市"


def _head(url, nbytes=4096, timeout=25):
    """只取文件前 nbytes 字节——探针不该为了验证表头下载整个数据集。

    Range 请求：GitHub raw 与 jsDelivr 都支持；若服务端忽略 Range 则返回 200 + 全量，两者都接受。
    """
    r = net.get(url, timeout=timeout, headers={**UA, "Range": f"bytes=0-{nbytes - 1}"},
                accept_status=(200, 206))
    return r.text


# GitHub 托管文件的镜像候选（按优先级）
# 依据：raw.githubusercontent.com 在国内网络下会**间歇性整体超时**
# （实测同一时刻 raw 25 秒无响应，jsDelivr 同内容 0.46 秒返回）
GH_MIRRORS = [
    ("jsDelivr CDN", "https://cdn.jsdelivr.net/gh/{repo}@{ref}/{path}"),
    ("GitHub raw", "https://raw.githubusercontent.com/{repo}/{ref}/{path}"),
]


def _gh_head(repo, ref, path, nbytes=4096, timeout=25):
    """镜像优先取文件头部。返回 (文本, 实际命中的镜像名)。"""
    errs = []
    for label, tpl in GH_MIRRORS:
        url = tpl.format(repo=repo, ref=ref, path=path)
        try:
            return _head(url, nbytes=nbytes, timeout=timeout), label
        except Exception as e:                                 # noqa: BLE001
            errs.append(f"{label}={type(e).__name__}")
    raise RuntimeError("全部镜像失败（" + "，".join(errs) + "）")


def _housing():
    """70 城房价指数：只取表头附近验证列结构。"""
    body, via = _gh_head("hugohe3/70cityprice", "main", "70cityprice.csv")
    lines = [x for x in body.splitlines() if x.strip()]
    assert len(lines) >= 2, f"内容异常（{len(lines)} 行）"
    head = lines[0]
    # 注意：该文件表头是英文列名，不是中文城市名——抽查英文列名才有意义
    for col in ("CITY", "CommodityHouseIDX", "ResidentIDX"):
        assert col in head, f"关键列丢失: {col}"
    return f"经 {via} · 列结构正常（{len(head.split(','))} 列）"


def _cost():
    """生活成本数据集：只取表头附近验证关键列仍在。"""
    body, via = _gh_head("ankitlehra/China-Living-Costs-Tableau", "main", "China.csv")
    head = body.split("\n", 1)[0]
    for col in ("Average Monthly Net Salary",
                "Meal (Inexpensive Restaurant)",
                "Apartment (1 bedroom) in City Centre"):
        assert col in head, f"关键列丢失: {col}"
    return f"经 {via} · 列结构正常（{len(head.split(','))} 列）"


def _poi():
    """OSM Overpass：用最轻的计数查询探活，并校验不是静默全 0。"""
    q = ('[out:json][timeout:60];\n'
         'area["name"="成都市"]["admin_level"="5"]->.a;\n'
         'node["amenity"="restaurant"](area.a); out count;')
    r = net.post("https://overpass-api.de/api/interpreter",
                 data={"data": q}, timeout=90)
    els = r.json().get("elements", [])
    assert els, "无返回元素"
    total = int(els[0]["tags"]["total"])
    assert total > 100, f"成都餐厅计数异常({total})，可能是 area 库不同步"
    return f"成都餐厅 {total} 家"


def _cr12306():
    """铁路数据仓库：验证 gh-pages 分支仍可访问（不下载 36MB 明细）。"""
    r = net.get("https://raw.githubusercontent.com/HerbertHe/cr-12306-train-info/"
                "gh-pages/summary.json", timeout=40, headers=UA)
    assert len(r.content) > 100, "summary.json 内容过小"
    return f"summary 可访问（{len(r.content) / 1024:.1f} KB）"


def _control():
    """对照探针：请求一个已知稳定的端点，用于区分"源挂了"与"本机链路抖了"。

    没有这一步，一次网络抖动就会被报成"关键源故障"——本轮实测中确实发生过
    （raw.githubusercontent 间歇性超时，被误报为 numbeo 源故障）。
    """
    r = net.get_json("https://api.open-meteo.com/v1/forecast", params={
        "latitude": 0, "longitude": 0, "current": "temperature_2m",
    }, timeout=20, headers=UA)
    assert r["current"]["temperature_2m"] is not None
    return "对照端点正常"


PROBES = {
    "modood_admin":     ("行政区划", _admin),
    "stats70_house":    ("70 城房价指数", _housing),
    "nasa_power": ("NASA POWER 气候", _nasa_power),
    "openmeteo_air":    ("Open-Meteo 空气质量", _om_air),
    "openmeteo_geo":    ("Open-Meteo 地理编码", _om_geo),
    "numbeo_snapshot":  ("生活成本数据集", _cost),
    "osm_overpass":     ("OSM Overpass POI", _poi),
    "cr12306":          ("铁路车次数据", _cr12306),
}

MARK = {"ok": "✓", "flaky": "~", "down": "✗", "unknown": "?"}


def main():
    ap = argparse.ArgumentParser(description="中国城市数据源健康探针")
    ap.add_argument("--critical", action="store_true", help="只探关键源")
    ap.add_argument("--no-control", action="store_true", help="跳过对照探针")
    ap.add_argument("--json", action="store_true", help="JSON 输出")
    a = ap.parse_args()

    targets = {k: v for k, v in PROBES.items()
               if not a.critical or k in CRITICAL}

    # ---- 0. 对照探针：先确认本机出口链路是否正常 ----
    net_ok, net_detail = True, "对照端点正常"
    if not a.no_control:
        try:
            net_detail = _control()
        except Exception as e:                                 # noqa: BLE001
            net_ok, net_detail = False, f"{type(e).__name__}: {e}"[:100]

    results = []
    for sid, (label, fn) in targets.items():
        t0 = time.time()
        try:
            detail, status = fn(), "ok"
        except Exception as e:                                 # noqa: BLE001
            # 失败先重试一次：区分"瞬时抖动"与"真的挂了"
            time.sleep(4)
            try:
                detail, status = fn(), "flaky"
            except Exception as e2:                            # noqa: BLE001
                detail = f"{type(e2).__name__}: {e2}"[:150]
                # 对照探针也失败 → 结论不可信，不下"源挂了"的判断
                status = "down" if net_ok else "unknown"
        results.append({
            "source_id": sid, "label": label, "status": status,
            "latency_s": round(time.time() - t0, 1),
            "critical": sid in CRITICAL, "detail": detail,
        })

    n_down = [r for r in results if r["status"] == "down"]
    n_flaky = [r for r in results if r["status"] == "flaky"]
    n_unk = [r for r in results if r["status"] == "unknown"]
    down_c = [r for r in n_down if r["critical"]]

    if a.json:
        print(json.dumps({"net_ok": net_ok, "net_detail": net_detail,
                          "results": results}, ensure_ascii=False, indent=2))
    else:
        print("=" * 96)
        print("数据源健康探测")
        print("=" * 96)
        print(f"  对照探针：{'✓ 正常' if net_ok else '✗ 异常'} · {net_detail}")
        if not net_ok:
            print("  ⚠️  本机出口链路异常，下方源异常**不可作为判定依据**（状态会标为 ?）")
        print()
        print(f"  {'source_id':<20}{'维度':<20}{'状态':<7}{'耗时':>7}  说明")
        for r in results:
            print(f"{'★' if r['critical'] else ' '} {r['source_id']:<20}{r['label']:<20}"
                  f"{MARK[r['status']]:<7}{r['latency_s']:>6}s  {r['detail']}")
        print("\n  图例：✓正常  ~重试后成功（链路抖动，非源故障）  ✗故障  ?结论不可信（本机链路异常）")
        print("  ★ = 关键源（挂掉直接影响对外交付）")
        print(f"\n  探测 {len(results)} 个源：正常 {len([r for r in results if r['status'] == 'ok'])}"
              f" · 抖动 {len(n_flaky)} · 故障 {len(n_down)} · 不可判 {len(n_unk)}")
        if down_c:
            print(f"\n  ⚠️  关键源故障，请按 DATA_OPS.md 的替代预案切换："
                  f"{', '.join(r['source_id'] for r in down_c)}")
        if n_flaky:
            print(f"\n  · 抖动源（重试后成功，建议观察是否恶化）："
                  f"{', '.join(r['source_id'] for r in n_flaky)}")

    if not net_ok:
        return 3
    if down_c:
        return 2
    if n_down or n_flaky:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
