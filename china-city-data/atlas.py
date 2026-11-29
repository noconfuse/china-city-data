#!/usr/bin/env python3
"""逐城资料档案（atlas）——把「查数据」这件事本身做成可积累的资产。

背景：337 个城市的八大类不可能一次扫完。之前按「哪个城市有表」批量试，
结果是每次都要重新查一遍已经查过的城市，而且结论只留在对话里，下次忘了。
改成一座城市一个档案：查了什么源、拿到了什么、卡在哪、下一步做什么，全部落盘。

状态机（决定这座城市还能不能推进）：
  pending        未查
  probing        查过一部分，还没结论
  ocr_pending    找到了表格，但表格是图片/扫描 PDF，已存证，等 OCR
  verified       八类齐全且过完整性硬校验，可入库
  no_public_data 公开渠道穷尽，确认政府口径不发布分项（不是「没查到」）

用法：
  python atlas.py init            # 从 city 表建 337 城骨架（幂等）
  python atlas.py ls --status pending --limit 20
  python atlas.py show 杭州
  python atlas.py paths 杭州 --gate
  python atlas.py paths 杭州 --mark yearbook --state tried_ok --note "年鉴13-01 给全体居民八类"
  python atlas.py due
  python atlas.py evidence 杭州 --kind bulletin_image --url ... --file ... --finding ...
  python atlas.py set 杭州 --status ocr_pending --next "OCR evidence/..."
  python atlas.py report

两条纪律：
  1. status=no_public_data 必须先把 6 条标准路径里的市级 5 条都试完（--force 才能绕过），
     否则「没找到」会被误当成「不存在」，把还有希望的城市永久判死。
  2. 已收录不等于查完了。年鉴每年更新，verified 但期号偏旧的城市进 due 复查队列。
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from datetime import datetime, timezone

BASE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(BASE, "data", "citydata.db")
ATLAS = os.path.join(BASE, "atlas")
CITIES = os.path.join(ATLAS, "cities")
EVID = os.path.join(ATLAS, "evidence")

STATUSES = ["pending", "probing", "ocr_pending", "verified", "no_public_data"]
STATUS_ZH = {
    "pending": "未查",
    "probing": "查证中",
    "ocr_pending": "待 OCR",
    "verified": "已收录",
    "no_public_data": "官方不发布",
}

# 能级越靠前越先查：一线 > 新一线 > 二线 ……
TIER_ORDER = {"一线": 1, "新一线": 2, "二线": 3, "三线": 4, "四线": 5, "五线": 6}

# ---------------------------------------------------------------- 标准查证路径
# 「没找到」不是一个结论，而是一组路径都试过了才成立的结论。
# 每条路径的判定要点写在 gate 里——这是踩过的坑，不是通用常识。
STANDARD_PATHS = [
    {
        "id": "bulletin",
        "zh": "市国民经济和社会发展统计公报",
        "gate": "要找的是「人均消费支出及构成」这几个字（表格或饼图）。"
                "只有总数不算；只有城镇/农村分列不算。摘要里看不到表，必须开原文。"
                "**全文要搜「构成」二字**——珠海把整张「表14 全体居民人均消费支出及其构成」"
                "（绝对值+占比两列）直接放进公报，只读正文叙述会漏掉。",
        "level": "city",
    },
    {
        "id": "yearbook",
        "zh": "市统计年鉴·人民生活篇",
        "gate": "关键是表头要有「全体居民」列——大连 13-7、沈阳 11-1 都只有城镇/农村两列，不能收。"
                "表名有三种写法都要认：①全体居民（泉州 4-7）②全市居民/总平均（常州 8-7，"
                "紧邻的 8-8 才是城镇，同上海 9.13）③分地区…取全市列（南通 5-2）。"
                "在线版三种形态按成本排序：光盘版 HTML（index-cn.htm+cn/html）> 整本 PDF"
                "（pdftotext -layout 十几秒）> 扫描 JPG（人工判读或 Vision OCR）；"
                "先看目录链接后缀判断成本。有 Excel 整包 zip 时优先（杭州 187 个 xls）。"
                "初筛可用年鉴站目录页判定「有没有全体居民表」，但数值必须回官方站取。",
        "level": "city",
    },
    {
        "id": "people_bulletin",
        "zh": "市「人民生活」专项统计公报",
        "gate": "有些市把人民生活单独发一份（如杭州「年度人民生活等相关统计数据公报」）。"
                "实测杭州这份只有三个总数，但口径栏位是全体居民，值得一读。",
        "level": "city",
    },
    {
        "id": "annual_data",
        "zh": "统计局「年度数据 / 统计数据」栏目",
        "gate": "按专题分页（如「7、人民生活」）。常只给可支配收入与消费支出总数，"
                "但能确认该市是否发布过全体居民口径。"
                "**「进度数据 / 统计月报 / 综合月度数据」是另一回事，必须单独翻**："
                "宁波把它做成固定表「居民收支」（全体/城镇/农村三列八大类齐全），"
                "重庆「综合月度数据」每月一张「人民生活-全体居民收支」固定表，"
                "**取 12 月那一期就是全年值**（1-12 月），比公报稳。",
        "level": "city",
    },
    {
        "id": "survey_team",
        "zh": "国家统计局XX调查队专项分析",
        "gate": "住户调查的原始生产方，常比公报早半个月，且会写「八大类七升一降」之类的结构分析。"
                "出现结构描述但没给全量数值时，只能当线索，不能反推。"
                "优先找「十四五」「X 周年」等回顾类专题——回顾稿必须附多年完整表（舟山 表2 给了六年八类），"
                "年度短稿只需报增速，反而常缺绝对值。"
                "**最高的命中词是《XX市居民收入和消费支出情况》**：南宁、厦门都是这个标题，"
                "格式固定——收入四项 → 消费支出八类+占比 → 末尾「附注 1.指标解释…消费支出包括"
                "食品烟酒、衣着…八大类」。看到末尾那段指标解释就必有八类。"
                "这类发布稿常由央广网/国信房地产信息网等官方媒体转载，**转载可用**（2026-10-18 口径放宽），"
                "判据是发布主体权威 + 八项和与总数吻合。",
        "level": "city",
    },
    {
        "id": "province_yearbook",
        "zh": "省级统计年鉴·分市表",
        "gate": "只有给「全体居民」完整八类才收。实测山东 10-18 给全 16 市；"
                "河南/河北/江苏/广东只拆食品烟酒，福建只给城镇。省年鉴越像全表，越要核对口径列。",
        "level": "province",
    },
]

PATH_STATES = ["todo", "tried_empty", "tried_ok", "na"]
PATH_STATE_ZH = {
    "todo": "未试",
    "tried_empty": "试过·无",
    "tried_ok": "拿到",
    "na": "不适用",
}


def default_paths() -> dict:
    return {p["id"]: {"state": "todo", "note": "", "url": ""} for p in STANDARD_PATHS}


def ensure_paths(d: dict) -> dict:
    """老档案没有 paths 字段，读的时候补上（不写盘，避免 337 次 IO）。"""
    if "paths" not in d:
        d["paths"] = default_paths()
    else:
        base = default_paths()
        for k, v in base.items():
            d["paths"].setdefault(k, v)
    return d


def exhaustive(d: dict) -> tuple[bool, list[str]]:
    """市级路径是否已穷尽。穷尽才有资格判 no_public_data。"""
    left = [
        p["id"] for p in STANDARD_PATHS
        if p["level"] == "city"
        and d["paths"].get(p["id"], {}).get("state") == "todo"
    ]
    return (not left), left


def now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def city_path(code: str) -> str:
    return os.path.join(CITIES, f"{code}.json")


def load(code_or_name: str) -> dict:
    """按 code 或城市名读档案。"""
    p = city_path(code_or_name)
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            return ensure_paths(json.load(f))
    # 按名字找
    hits = []
    for fn in os.listdir(CITIES):
        if not fn.endswith(".json"):
            continue
        with open(os.path.join(CITIES, fn), encoding="utf-8") as f:
            d = json.load(f)
        if d["city"] == code_or_name or code_or_name in d["city"]:
            hits.append(d)
    if len(hits) == 1:
        return ensure_paths(hits[0])
    if not hits:
        sys.exit(f"找不到城市档案：{code_or_name}")
    sys.exit(f"「{code_or_name}」匹配到多个：{[h['city'] for h in hits]}")


def save(d: dict) -> None:
    d["updated_at"] = now()
    os.makedirs(CITIES, exist_ok=True)
    with open(city_path(d["city_code"]), "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
        f.write("\n")


def all_profiles() -> list[dict]:
    out = []
    for fn in sorted(os.listdir(CITIES)):
        if fn.endswith(".json"):
            with open(os.path.join(CITIES, fn), encoding="utf-8") as f:
                out.append(json.load(f))
    return out


# ---------------------------------------------------------------- 建骨架
def cmd_init(args) -> None:
    os.makedirs(CITIES, exist_ok=True)
    os.makedirs(EVID, exist_ok=True)
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "select city_code, name, province_name, tier from city where is_active=1 order by city_code"
    ).fetchall()

    # 库内已有八大类的城市，直接回填成 verified，避免重复劳动
    have = {}
    for r in conn.execute(
        """select city_code, metric_code, value, period, source_ref
           from city_metric where metric_code like 'spend.%' and confidence='high'"""
    ):
        have.setdefault(r["city_code"], {})[r["metric_code"]] = r

    created = 0
    for r in rows:
        code = r["city_code"]
        if os.path.exists(city_path(code)):
            continue
        d = {
            "city_code": code,
            "city": r["name"],
            "province": r["province_name"],
            "tier": r["tier"] or "",
            "status": "pending",
            "period": "2025-12",
            "scope": "全体居民",
            "total": None,
            "items": {},
            "evidence": [],
            "attempts": [],
            "blockers": [],
            "paths": default_paths(),
            "next_action": "查 2025 年市统计公报 / 统计年鉴 / 调查总队，确认是否发布全体居民八大类",
            "created_at": now(),
            "updated_at": now(),
        }
        if code in have:
            m = have[code]
            d["status"] = "verified"
            d["total"] = m["spend.total"]["value"]
            d["items"] = {
                k.split(".", 1)[1]: v["value"] for k, v in m.items() if k != "spend.total"
            }
            d["evidence"].append({
                "kind": "db_backfill",
                "url": "",
                "file": "",
                "label": "库内既有数据回填",
                "finding": m["spend.total"]["source_ref"] or "",
                "checked_at": now(),
            })
            d["next_action"] = ""
        save(d)
        created += 1

    print(f"新建档案 {created} 份，总计 {len(os.listdir(CITIES))} 份")


# ---------------------------------------------------------------- 查询
def cmd_ls(args) -> None:
    ps = all_profiles()
    if args.status:
        want = set()
        for s in args.status:
            want.add(s)
        ps = [p for p in ps if p["status"] in want]
    ps.sort(key=lambda p: (TIER_ORDER.get(p.get("tier", ""), 9), p["city_code"]))
    if args.limit:
        ps = ps[: args.limit]
    for p in ps:
        total = f"{p['total']:,.0f}" if p.get("total") else "—"
        print(f"{p['city_code']}  {p['city']:6s} {p.get('tier',''):4s} "
              f"{STATUS_ZH[p['status']]:6s} {total:>10s}  {p.get('next_action','')[:60]}")
    print(f"--- {len(ps)} 城")


def cmd_show(args) -> None:
    p = load(args.city)
    print(json.dumps(p, ensure_ascii=False, indent=2))


def cmd_report(args) -> None:
    ps = all_profiles()
    from collections import Counter
    c = Counter(p["status"] for p in ps)
    print(f"档案总数 {len(ps)}")
    for s in STATUSES:
        print(f"  {STATUS_ZH[s]:6s} {c.get(s, 0):4d}")
    # 按能级看进度
    print("\n按能级：")
    for t in ["一线", "新一线", "二线", "三线", "四线", "五线"]:
        sub = [p for p in ps if p.get("tier") == t]
        if not sub:
            continue
        cc = Counter(p["status"] for p in sub)
        print(f"  {t:4s} 共{len(sub):4d}  "
              f"已收录 {cc.get('verified',0):3d}  "
              f"待OCR {cc.get('ocr_pending',0):3d}  "
              f"查证中 {cc.get('probing',0):3d}  "
              f"不发布 {cc.get('no_public_data',0):3d}  "
              f"未动 {cc.get('pending',0):3d}")
    ver = [p for p in ps if p["status"] == "verified"]
    if ver:
        print(f"\n已收录 {len(ver)} 城：" + "、".join(p["city"] for p in ver))


# ---------------------------------------------------------------- 写档案
def cmd_evidence(args) -> None:
    p = load(args.city)
    d = os.path.join(EVID, p["city_code"])
    os.makedirs(d, exist_ok=True)
    ev = {
        "kind": args.kind,
        "url": args.url or "",
        "file": args.file or "",
        "label": args.label or "",
        "finding": args.finding or "",
        "checked_at": now(),
    }
    p["evidence"].append(ev)
    if args.status:
        p["status"] = args.status
    if args.next_action is not None:
        p["next_action"] = args.next_action
    if args.blocker:
        p.setdefault("blockers", []).append(args.blocker)
    save(p)
    print(f"{p['city']} 记一条证据（{args.kind}），当前状态 {STATUS_ZH[p['status']]}")


def cmd_attempt(args) -> None:
    p = load(args.city)
    p["attempts"].append({
        "date": datetime.now().strftime("%Y-%m-%d"),
        "source": args.source,
        "url": args.url or "",
        "result": args.result,
    })
    if args.status:
        p["status"] = args.status
    if args.next_action is not None:
        p["next_action"] = args.next_action
    if args.blocker:
        p.setdefault("blockers", []).append(args.blocker)
    save(p)
    print(f"{p['city']} 记一次查证：{args.result[:50]} → {STATUS_ZH[p['status']]}")


def cmd_set(args) -> None:
    p = load(args.city)
    if args.status:
        if args.status not in STATUSES:
            sys.exit(f"status 只能是 {STATUSES}")
        if args.status == "no_public_data":
            ok, left = exhaustive(p)
            if not ok and not args.force:
                sys.exit(
                    f"⚠ {p['city']} 还有 {len(left)} 条市级路径没试：{left}\n"
                    f"  「没找到」≠「官方不发布」。真要走这一步加 --force，"
                    f"并写清 blockers。"
                )
        p["status"] = args.status
    if args.total is not None:
        p["total"] = args.total
    if args.next_action is not None:
        p["next_action"] = args.next_action
    if args.data:
        # --data '{"food": 123, ...}' 一并写入候选分项（只在 verified 时可信）
        p["items"] = json.loads(args.data)
    save(p)
    print(json.dumps({k: p[k] for k in ("city", "status", "total", "items")},
                     ensure_ascii=False))


def cmd_paths(args) -> None:
    p = load(args.city)
    if args.mark:
        if args.mark not in p["paths"]:
            sys.exit(f"未知路径 {args.mark}，可选 {list(p['paths'])}")
        if args.state and args.state not in PATH_STATES:
            sys.exit(f"state 只能是 {PATH_STATES}")
        cur = p["paths"][args.mark]
        if args.state:
            cur["state"] = args.state
        if args.note is not None:
            cur["note"] = args.note
        if args.url is not None:
            cur["url"] = args.url
        save(p)
    ok, left = exhaustive(p)
    print(f"{p['city']}（{p['tier']}）当前状态 {STATUS_ZH[p['status']]}")
    print(f"{'路径':<28s} {'状态':<8s} 说明")
    for meta in STANDARD_PATHS:
        pid = meta["id"]
        cur = p["paths"][pid]
        lvl = "" if meta["level"] == "city" else "（省级，可选）"
        print(f"  {meta['zh'] + lvl:<30s} {PATH_STATE_ZH[cur['state']]:<8s} {cur['note'][:70]}")
    print()
    if ok:
        print("市级路径已穷尽 → 若无结果，可判「官方不发布分项」(no_public_data)")
    else:
        print(f"还差 {len(left)} 条市级路径未试：{left}")
    if args.gate:
        print()
        for meta in STANDARD_PATHS:
            print(f"[{meta['id']}] {meta['gate']}")
            print()


def cmd_due(args) -> None:
    """复查队列：数据会随新年鉴/新公报更新，「没有」不是永久的。"""
    ps = [ensure_paths(p) for p in all_profiles()]
    from datetime import date
    today = date.today().isoformat()
    rows = []
    for p in ps:
        if p["status"] == "verified":
            # 已收录但期号不是最新年度 → 待升级
            per = (p.get("period") or "")[:4]
            if per and per < "2025":
                rows.append((TIER_ORDER.get(p.get("tier", ""), 9), p["city"],
                             f"已收录但为 {per} 期，等新一期年鉴/公报", p.get("next_action", "")))
        elif p["status"] == "no_public_data":
            rv = p.get("revisit_at") or ""
            if not rv or rv <= today:
                rows.append((TIER_ORDER.get(p.get("tier", ""), 9), p["city"],
                             f"曾判官方不发布，复查期 {rv or '未设'}", p.get("next_action", "")))
    rows.sort()
    if args.limit:
        rows = rows[: args.limit]
    for _, city, why, nxt in rows:
        print(f"{city:6s} {why:36s} {nxt[:50]}")
    print(f"--- {len(rows)} 城待复查")


def main() -> None:
    ap = argparse.ArgumentParser(description="逐城八大类资料档案")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init").set_defaults(fn=cmd_init)

    q = sub.add_parser("ls")
    q.add_argument("--status", nargs="*")
    q.add_argument("--limit", type=int)
    q.set_defaults(fn=cmd_ls)

    q = sub.add_parser("show")
    q.add_argument("city")
    q.set_defaults(fn=cmd_show)

    sub.add_parser("report").set_defaults(fn=cmd_report)

    q = sub.add_parser("evidence")
    q.add_argument("city")
    q.add_argument("--kind", required=True,
                   help="bulletin_html / bulletin_pdf / bulletin_image / yearbook / survey_team / ocr")
    q.add_argument("--url")
    q.add_argument("--file")
    q.add_argument("--label")
    q.add_argument("--finding")
    q.add_argument("--status")
    q.add_argument("--next-action", dest="next_action")
    q.add_argument("--blocker")
    q.set_defaults(fn=cmd_evidence)

    q = sub.add_parser("attempt")
    q.add_argument("city")
    q.add_argument("--source", required=True)
    q.add_argument("--url")
    q.add_argument("--result", required=True)
    q.add_argument("--status")
    q.add_argument("--next-action", dest="next_action")
    q.add_argument("--blocker")
    q.set_defaults(fn=cmd_attempt)

    q = sub.add_parser("set")
    q.add_argument("city")
    q.add_argument("--status")
    q.add_argument("--total", type=float)
    q.add_argument("--data")
    q.add_argument("--next-action", dest="next_action")
    q.add_argument("--force", action="store_true",
                   help="跳过「市级路径未穷尽」的拦截（慎用）")
    q.set_defaults(fn=cmd_set)

    q = sub.add_parser("paths", help="看/推进标准查证路径")
    q.add_argument("city")
    q.add_argument("--mark", help="路径 id：bulletin / yearbook / people_bulletin / "
                                  "annual_data / survey_team / province_yearbook")
    q.add_argument("--state", help="todo / tried_empty / tried_ok / na")
    q.add_argument("--note")
    q.add_argument("--url")
    q.add_argument("--gate", action="store_true", help="打印每条路径的判定要点")
    q.set_defaults(fn=cmd_paths)

    q = sub.add_parser("due", help="复查队列")
    q.add_argument("--limit", type=int)
    q.set_defaults(fn=cmd_due)

    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
