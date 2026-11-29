#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""从「数通电子版」统计年鉴 HTML 里抽表格。

2026-10-19 第 13 批：浙江统计年鉴 2025 在线版（`indexcn.html` + `cn/html/xx-x 表名.html`）
不是图片、不是 PDF，表体是内联 JSON：

    var data = {"templetname":"各市城镇居民人均消费支出情况（2024年）",
                "data":[["城市","城镇居民人均消费支出","",...], [...], ...], ...};
    $('.book').html(createHandsontable(data))

这类页面**零 OCR、零正则猜数**，是本项目目前见到的最高保真形态。
本工具只做一件事：把 `data` 数组原样吐出来，合并表头（两行表头很常见），
换行打印，一眼就能看出「有没有全体居民列」「有没有八类分项」。

用法：
    python tools/yb_table.py 表17-24.html
    python tools/yb_table.py 表17-24.html --json     # 给下游脚本吃

判定要点（照 SOURCE_SURVEY_SPEND.md）：
  · 只看**列头**，不看表名 —— 「各市城镇居民人均消费支出情况」是八类，
    辽宁「各地区城市居民平均每人全年消费支出」就只是总数。
  · 两行表头的表，第二行才是真正的类目名；本工具会把它拼到第一行后面。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

DATA_RE = re.compile(r"var\s+data\s*=\s*(\{.*?\})\s*;\s*(?:\n|\$)", re.S)


def load(html: str) -> dict:
    m = DATA_RE.search(html)
    if not m:
        sys.exit("这个页面里没有 var data = {...}，不是数通模板的年鉴表页")
    return json.loads(m.group(1))


def rows(d: dict) -> list[list[str]]:
    """合并两行表头：第一行给出分组（此处多为空），第二行给出类目。"""
    raw = [list(r) for r in d["data"]]
    if not raw:
        return raw
    out = []
    head = raw[0]
    # 判两行表头：第二行首列为空、而第一行首列非空 → 是双层表头
    if len(raw) > 1 and not str(raw[1][0]).strip() and str(raw[0][0]).strip():
        sub = raw[1]
        merged = []
        for i, cell in enumerate(head):
            a = str(cell).strip()
            b = str(sub[i]).strip() if i < len(sub) else ""
            merged.append(f"{a} {b}".strip() or "")
        out.append(merged)
        body = raw[2:]
    else:
        out.append([str(c).strip() for c in head])
        body = raw[1:]
    for r in body:
        out.append([str(c).strip() for c in r])
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("path")
    ap.add_argument("--json", action="store_true", help="输出 JSON 而不是对齐文本")
    args = ap.parse_args()

    d = load(Path(args.path).read_text(encoding="utf-8", errors="ignore"))
    rs = rows(d)
    if args.json:
        print(json.dumps({"title": d.get("templetname", ""), "rows": rs}, ensure_ascii=False, indent=1))
        return

    print(f"【{d.get('templetname','')}】  单位：{d.get('unit','未标注')}\n")
    for r in rs:
        print(" | ".join(c if c else "·" for c in r))


if __name__ == "__main__":
    main()
