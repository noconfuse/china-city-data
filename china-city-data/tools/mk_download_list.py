#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 find_yearbook.py 的输出里，挑每个城「最新一年」的年鉴附件，生成下载清单。

用法: python tools/mk_download_list.py /tmp/yb_*.txt > /tmp/dl.tsv
输出 TSV: city<TAB>url<TAB>label
"""
import re
import sys
from urllib.parse import urlparse

YEAR = re.compile(r'(20\d{2})')
BIN = re.compile(r'\.(pdf|zip|xls|xlsx|rar|7z)([?&#]|$)', re.I)

best = {}
for path in sys.argv[1:]:
    city = None
    for line in open(path, encoding='utf-8'):
        line = line.rstrip('\n')
        if line.startswith('### '):
            city = line[4:].split(' [')[0].strip()
            continue
        m = re.search(r'附件\s+\[(.*?)\]\s+(\S+)', line)
        if not m or not city:
            continue
        label, url = m.group(1).strip(), m.group(2).strip()
        if not BIN.search(url):
            continue
        blob = label + ' ' + url
        ys = [int(y) for y in YEAR.findall(blob)]
        year = max(ys) if ys else 0
        # 优先：年份大、同城已有时不重复
        key = city
        if key not in best or year > best[key][0]:
            best[key] = (year, url, label)

for city, (year, url, label) in sorted(best.items()):
    print(f'{city}\t{url}\t{label}')
