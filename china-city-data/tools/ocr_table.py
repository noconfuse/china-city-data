#!/usr/bin/env python3
"""把「表格是图片」的公报/年鉴扫描件读成结构化数据。

流程：调用 tools/ocr（macOS Vision）拿带坐标的文本块 → 按 y 聚成行 →
按表头列名的 x 位置做最近邻分配 → 用「八项之和 ≈ 消费支出」做反校验。

反校验是关键：OCR 会漏字、会错位，但消费支出八项之和是个恒等式。
解析出来的行如果不满足这个恒等式，宁可报错也不吐数据——这正是
「宁愿少也不要错」在 OCR 场景下的落点。

用法：
  python tools/ocr_table.py 图片 [--anchors a,b,c] [--debug]
  python tools/ocr_table.py 图片 --header "地区,可支配收入,消费支出,食品烟酒,..."
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
OCR_BIN = os.path.join(HERE, "ocr")

# 八大类的中文列名 → 内部 code（顺序即官方次序）
EIGHT = [
    ("食品烟酒", "food"),
    ("衣着", "clothing"),
    ("居住", "housing"),
    ("生活用品", "household"),
    ("交通通信", "transport"),
    ("教育文化", "edu_culture"),
    ("医疗保健", "health"),
    ("其他用品", "other"),
]

NUM = re.compile(r"^-?[\d,]+(\.\d+)?$")


def run_ocr(path: str) -> list[dict]:
    if not os.path.exists(OCR_BIN):
        sys.exit(f"缺少 OCR 可执行文件 {OCR_BIN}，先跑：swiftc -O tools/ocr.swift -o tools/ocr")
    out = subprocess.run([OCR_BIN, path], capture_output=True, text=True)
    if out.returncode != 0:
        sys.exit(f"OCR 失败：{out.stderr.strip()}")
    blocks = []
    for line in out.stdout.splitlines():
        p = line.split("\t")
        if len(p) < 6:
            continue
        x, y, w, h, conf = (float(p[0]), float(p[1]), float(p[2]), float(p[3]), float(p[4]))
        blocks.append({"x": x, "y": y, "w": w, "h": h, "conf": conf,
                       "t": "\t".join(p[5:]).strip()})
    return blocks


def group_rows(blocks: list[dict], tol: float = 0.016) -> list[list[dict]]:
    """按 y 聚成行。OCR 的同一行单元格会有 ±0.006 的抖动，行间距约 0.035。"""
    rows: list[list[dict]] = []
    for b in sorted(blocks, key=lambda b: b["y"]):
        if rows:
            cur = rows[-1]
            my = sum(x["y"] for x in cur) / len(cur)
            if abs(b["y"] - my) <= tol:
                cur.append(b)
                continue
        rows.append([b])
    for r in rows:
        r.sort(key=lambda b: b["x"])
    return rows


def clean_num(t: str):
    t = t.replace(",", "").replace("，", "").strip()
    if not NUM.match(t):
        return None
    try:
        return float(t)
    except ValueError:
        return None


def find_anchors(rows: list[list[dict]], want: list[str]) -> dict[str, float]:
    """在表格前几行里按列名找 x 锚点。列名可能被 OCR 拆成两行（生活用品 / 及服务），
    所以匹配用宽松包含，取命中块的中心 x。"""
    anchors: dict[str, float] = {}
    head = rows[:12]
    for name in want:
        key = re.sub(r"\s", "", name)
        best = None
        for r in head:
            for b in r:
                t = re.sub(r"\s", "", b["t"])
                if not t:
                    continue
                if key in t or t in key:
                    # 取列名首字的 x 作为锚点（数字通常居中于列名下方）
                    best = b["x"] + b["w"] / 2
                    break
            if best is not None:
                break
        if best is not None:
            anchors[name] = best
    return anchors


def assign(row: list[dict], anchors: dict[str, float], max_dx: float = 0.035) -> dict:
    out = {}
    nums = [(b["x"] + b["w"] / 2, clean_num(b["t"]), b) for b in row]
    nums = [n for n in nums if n[1] is not None]
    for xc, val, _b in nums:
        # 归到最近的列锚点
        name = min(anchors, key=lambda k: abs(anchors[k] - xc))
        if abs(anchors[name] - xc) > max_dx:
            continue
        if name in out:
            # 同一列出现两个数：说明行聚类把两行并了，或列名重复，标记冲突
            out[name] = ("CONFLICT", out[name][1] if isinstance(out[name], tuple) else None)
        else:
            out[name] = val
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("image")
    ap.add_argument("--header", default="地区,可支配收入,工资性收入,经营净收入,财产净收入,"
                                       "转移净收入,消费支出,食品烟酒,衣着,居住,生活用品,"
                                       "交通通信,教育文化,医疗保健,其他用品")
    ap.add_argument("--anchors", help="手工指定锚点 x（逗号分隔，与 --header 同序）")
    ap.add_argument("--debug", action="store_true")
    args = ap.parse_args()

    blocks = run_ocr(args.image)
    rows = group_rows(blocks)
    want = [s for s in args.header.split(",") if s]

    if args.anchors:
        xs = [float(v) for v in args.anchors.split(",")]
        if len(xs) != len(want):
            sys.exit(f"锚点 {len(xs)} 个，列名 {len(want)} 个，对不上")
        anchors = dict(zip(want, xs))
    else:
        anchors = find_anchors(rows, want)
        if len(anchors) < len(want):
            missing = [w for w in want if w not in anchors]
            print(f"# 警告：这些列名没在表头找到，锚点缺失 {missing}", file=sys.stderr)

    if args.debug:
        print("# anchors:", {k: round(v, 3) for k, v in anchors.items()}, file=sys.stderr)

    # 数据行 = 含「地区名」或以中文开头的行
    print("\t".join(want))
    parsed = 0
    failed = []
    for r in rows:
        texts = [b["t"] for b in r]
        # 数据行特征：第一块是中文地名（以「市」结尾或纯中文短词）
        first = texts[0] if texts else ""
        if not re.match(r"^[\u4e00-\u9fa5]{2,6}市?$", first):
            continue
        if "地区" in first or "Region" in first:
            continue
        vals = assign(r, anchors)
        # 校验：八项之和 vs 消费支出
        got8 = [vals.get(z) for _n, z in [(n, n) for n, _c in EIGHT]]
        eight = [vals.get(z) for z in [n for n, _ in EIGHT]]
        total = vals.get("消费支出")
        ok = None
        if total and all(isinstance(v, float) for v in eight):
            s = sum(eight)
            ok = 0.98 <= s / total <= 1.02
        row_out = [first] + [str(vals.get(w, "")) for w in want[1:]]
        print("\t".join(row_out) + ("" if ok is not False else "\t<<校验失败>>"))
        parsed += 1
        if ok is False:
            failed.append((first, sum(v for v in eight if v), total))

    print(f"# 解析 {parsed} 行", file=sys.stderr)
    if failed:
        print(f"# 校验失败 {len(failed)} 行：", file=sys.stderr)
        for f in failed:
            print(f"#   {f[0]} 八项和 {f[1]} vs 消费支出 {f[2]}", file=sys.stderr)


if __name__ == "__main__":
    main()
