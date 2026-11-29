#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
把 data.json 注入模板，产出一个自包含的 HTML（单文件，双击即开）。

用法：
  python export_web.py && python build_site.py
"""
import json
import os

BASE = os.path.dirname(os.path.abspath(__file__))
TPL = os.path.join(BASE, "template.html")
DATA = os.path.join(BASE, "data.json")
OUT = os.path.join(os.path.dirname(BASE), "city-atlas.html")


def main():
    with open(TPL, encoding="utf-8") as f:
        tpl = f.read()
    with open(DATA, encoding="utf-8") as f:
        raw = f.read()

    # 防止数据里出现 </script> 提前闭合脚本块
    raw = raw.replace("</", "<\\/")
    json.loads(raw.replace("<\\/", "</"))          # 校验仍然是合法 JSON

    if "/*__DATA__*/" not in tpl:
        raise SystemExit("模板缺少 /*__DATA__*/ 占位符")

    html = tpl.replace("/*__DATA__*/", raw)
    with open(OUT, "w", encoding="utf-8") as f:
        f.write(html)

    kb = os.path.getsize(OUT) / 1024
    print(f"生成 {OUT} ({kb:.1f} KB · 自包含单文件)")


if __name__ == "__main__":
    main()
