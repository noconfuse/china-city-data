#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
通用「市统计年鉴」定位器。

用法:
    python tools/find_yearbook.py --province 甘肃省
    python tools/find_yearbook.py --cities 兰州,天水,张掖
    python tools/find_yearbook.py --province 甘肃省 --out /tmp/gs.txt

原理（三跳）:
  1. 域名矩阵：tjj.<py> / tj.<py> / stats.<py> / www.<py> / <py>，第一个 200 且 >3KB 的即统计局站；
     若都失败，回落到市政府主站。
  2. 从主站首页找「统计局」外链，进入统计局站。
  3. 在站内找含「年鉴」二字的链接（或 href 含 tjnj/nj），再进这些页面扒出
     .pdf / .zip / .xls / .xlsx / .htm 直链。

输出：每城列出候选附件（URL + 周边文字），供人工/脚本挑。
"""
import argparse
import concurrent.futures as cf
import os
import re
import sqlite3
import sys
from urllib.parse import urljoin
import json

import requests

requests.packages.urllib3.disable_warnings()

UA = ('Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36')
H = {'User-Agent': UA, 'Accept-Language': 'zh-CN,zh;q=0.9'}
TIMEOUT = 12
DB = os.path.join(os.path.dirname(__file__), '..', 'data', 'citydata.db')

FILE_RE = re.compile(r'\.(pdf|zip|xls|xlsx|rar|7z|htm|html)(\?|$)', re.I)
YEARBOOK_HINT = ('年鉴', 'tjnj', 'statistical yearbook', 'ndsj', '/nj/', 'njzx')
SKIP = ('javascript:', '#', 'mailto:')


def get(url, referer=None):
    hdr = dict(H)
    if referer:
        hdr['Referer'] = referer
    for u in (url, url.replace('https://', 'http://')):
        try:
            r = requests.get(u, headers=hdr, timeout=TIMEOUT, verify=False, allow_redirects=True)
            if r.status_code != 200:
                continue
            r.encoding = r.apparent_encoding or 'utf-8'
            return r
        except Exception:
            continue
    return None


def host_of(url):
    m = re.match(r'https?://([^/]+)', url or '')
    return (m.group(1) if m else '').lower()


def links(html):
    """返回 [(href, text)]，href 已做 urljoin。"""
    out = []
    for m in re.finditer(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', html, re.S):
        href = m.group(1).strip()
        if href.lower().startswith(SKIP):
            continue
        txt = re.sub(r'<[^>]+>', '', m.group(2)).strip()
        txt = re.sub(r'\s+', ' ', txt)
        out.append((href, txt))
    return out


def resolve(base, href):
    """用标准 urljoin 解析相对路径。"""
    if not href or href.lower().startswith(SKIP):
        return None
    try:
        return urljoin(base, href)
    except Exception:
        return None


def stats_site(py, main_hosts):
    """返回统计局站 URL；找不到则返回主站。站点必须属于本城（host 含拼音），避免泛解析。"""
    cands = [f'https://tjj.{py}.gov.cn/', f'https://tj.{py}.gov.cn/',
             f'https://stats.{py}.gov.cn/', f'https://tjj.{py}.gov.cn/index.html']
    for u in cands:
        r = get(u)
        if r and len(r.content) > 3000 and py in host_of(r.url):
            return u, r.text
    for u in main_hosts:
        r = get(u)
        if not r:
            continue
        # 找本城的「统计局」外链（必须 host 含本城拼音，否则会误抓「国家统计局」）
        for href, txt in links(r.text):
            if ('统计局' in txt and len(txt) <= 12) or re.search(r'/(tjj|tj|stats)/', href, re.I):
                u2 = resolve(r.url, href)
                if not u2 or py not in host_of(u2):
                    continue
                r2 = get(u2, r.url)
                if r2 and len(r2.content) > 2000:
                    return u2, r2.text
        return u, r.text
    return None, None


def yearbook_pages(url, html):
    """在页面里找「年鉴」相关链接，按「含年鉴+含年份+是二进制」优先排序。"""
    res = []
    for href, txt in links(html):
        u = resolve(url, href)
        if not u:
            continue
        blob = (txt + ' ' + href).lower()
        if '年鉴' in txt or any(k in blob for k in ('tjnj', '/nj/', 'ndsj', 'njzx')):
            res.append((u, txt))

    def score(item):
        u, t = item
        s = 0
        if '年鉴' in t:
            s += 10
        if re.search(r'20(1[8-9]|2[0-6])', t):
            s += 6
        if re.search(r'20(1[8-9]|2[0-6])', u):
            s += 3
        if re.search(r'\.(pdf|zip|xls|xlsx|rar|7z)([?&#]|$)', u, re.I):
            s += 8
        return -s
    res.sort(key=score)
    return res


def column_pages(url, html):
    """「数据/资料/统计信息」类栏目页，用于下钻找年鉴。"""
    res = []
    for href, txt in links(html):
        u = resolve(url, href)
        if not u:
            continue
        if any(k in txt for k in ('统计数据', '数据发布', '统计资料', '统计信息', '数据查询',
                                  '统计年鉴', '年鉴', '资料下载', '数据开放')) and len(txt) <= 16:
            res.append((u, txt))
    return res


def attachments(url, html):
    """页面里直接可取的**二进制**附件。"""
    out = []
    seen = set()
    for m in re.finditer(r'(?:href|src|filePath)="([^"]+)"', html):
        u = resolve(url, m.group(1))
        if not u or u in seen:
            continue
        if re.search(r'\.(pdf|zip|xls|xlsx|rar|7z)([?&#]|$)', u, re.I):
            seen.add(u)
            out.append(u)
    # 内联 JSON 里的 articleFiles / filePath
    for m in re.finditer(r'"filePath"\s*:\s*"([^"]+)"', html):
        u = resolve(url, m.group(1))
        if u and u not in seen:
            seen.add(u)
            out.append(u)
    return out


def scan_city(row):
    code, name, py, prov = row
    py = py.lower()
    main_hosts = [f'https://www.{py}.gov.cn/', f'https://{py}.gov.cn/']
    site, html = stats_site(py, main_hosts)
    if not site:
        return name, prov, 'NO_SITE', [], []

    atts = []
    seen_att = set()
    seen_page = set()
    hits = []

    def harvest(u, label):
        """在一页里找年鉴条目 + 二进制附件。"""
        r = get(u, site)
        if not r:
            return
        for a in attachments(r.url, r.text):
            if a not in seen_att:
                seen_att.add(a)
                atts.append((a, (label or '')[:24]))
        for u2, t2 in yearbook_pages(r.url, r.text):
            if u2 not in seen_page:
                seen_page.add(u2)
                hits.append((u2, t2))

    # 第一层：站首页
    for u, t in yearbook_pages(site, html):
        if u not in seen_page:
            seen_page.add(u)
            hits.append((u, t))
    for u, t in column_pages(site, html)[:6]:
        if u not in seen_page:
            seen_page.add(u)
            harvest(u, t)
    # 第二层：年鉴条目页
    for u, t in list(hits)[:14]:
        if re.search(r'\.(pdf|zip|xls|xlsx|rar|7z)([?&#]|$)', u, re.I):
            if u not in seen_att:
                seen_att.add(u)
                atts.append((u, (t or '直链')[:24]))
            continue
        harvest(u, t)
    return name, prov, site, hits[:12], atts[:30]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--province', default=None)
    ap.add_argument('--cities', default=None)
    ap.add_argument('--out', default=None)
    ap.add_argument('--workers', type=int, default=10)
    args = ap.parse_args()

    db = sqlite3.connect(DB)
    have = set(r[0] for r in db.execute(
        "select distinct city_code from city_metric where metric_code like 'spend.%' "
        "or metric_code like 'spend_urban.%'"))
    rows = db.execute('select city_code,name,name_en,province_name from city where is_active=1').fetchall()
    todo = [r for r in rows if r[0] not in have]
    if args.province:
        todo = [r for r in todo if r[3] == args.province]
    if args.cities:
        want = set(args.cities.split(','))
        todo = [r for r in todo if r[1] in want]
    print(f'待查 {len(todo)} 城', file=sys.stderr)

    lines = []
    with cf.ThreadPoolExecutor(args.workers) as ex:
        for res in ex.map(scan_city, todo):
            name, prov = res[0], res[1]
            if res[2] == "NO_SITE":
                lines.append(f'### {name} [{prov}] —— 站点全部不通')
                continue
            site, hits, atts = res[2], res[3], res[4]
            lines.append(f'### {name} [{prov}]  站点 {site}')
            for u, t in hits:
                lines.append(f'    栏目 {t[:40]:42s} {u}')
            for u, t in atts:
                lines.append(f'    附件 [{t[:24]:24s}] {u}')
            if not atts:
                lines.append('    (未抓到附件)')
    out = '\n'.join(lines)
    if args.out:
        open(args.out, 'w').write(out)
        print(f'写入 {args.out}', file=sys.stderr)
    else:
        print(out)


if __name__ == '__main__':
    main()
