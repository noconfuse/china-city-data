#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
省统计局「各市州年鉴」集中托管探测
====================================
两种高价值模式：
  A. 集中托管：省局站上有「各市州统计年鉴」栏目，所有下辖市州的年鉴 PDF 直链都挂在
     同一个栏目下，路径规律为 <栏目>/<市州拼音缩写>/<年月>/P*.pdf
     （湖北省统计局 tjsj/sjkscx/tjnj/gsztj/<缩写>/ 已验证覆盖 17 个市州）
  B. 指引页：省局站有一篇《XX统计年鉴及各市州统计年鉴查询方式》的科普/答疑文章，
     逐条列出每个市的年鉴在线查询网址
     （湖南省统计局 hntj/tjfx/cjwtjd/202107/t20210720_32185985.html 已验证）

用法：
  python tools/prov_yearbook.py --province 湖北省 --out /tmp/hb.txt
  python tools/prov_yearbook.py --all --out /tmp/all.txt
"""
import os
import re
import sqlite3
import sys
import json
import argparse
import concurrent.futures as cf
import requests

requests.packages.urllib3.disable_warnings()

H = {
    'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) '
                  'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122 Safari/537.36'
}
DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'data', 'citydata.db')

# 已知省局的「各市州年鉴」集中托管栏目入口
HOSTED = {
    '湖北省': 'https://tjj.hubei.gov.cn/tjsj/sjkscx/tjnj/gsztj/',
}

# 已知省局的「年鉴查询方式」指引页
GUIDE = {
    '湖南省': [
        'https://tjj.hunan.gov.cn/hntj/tjfx/cjwtjd/202107/t20210720_32185985.html',
        'https://tjj.hunan.gov.cn/hntj/tjfx/hntjnj/202107/t20210720_32185985.html',
    ],
}

# 各市州拼音缩写候选（省局目录名不一定等于拼音全称）
ABBR_CANDIDATES = {
    '武汉市': ['whs', 'wuhan', 'wh'], '黄石市': ['hss', 'huangshi', 'hs'],
    '十堰市': ['sys', 'shiyan', 'sy'], '宜昌市': ['ycs', 'yichang', 'yc'],
    '襄阳市': ['xys', 'xiangyang', 'xy'], '鄂州市': ['ezs', 'ezhou', 'ez'],
    '荆门市': ['jms', 'jingmen', 'jm'], '孝感市': ['xgs', 'xiaogan', 'xg'],
    '荆州市': ['jzs', 'jingzhou', 'jz'], '黄冈市': ['hgs', 'huanggang', 'hg'],
    '咸宁市': ['xns', 'xianning', 'xn'], '随州市': ['szs', 'suizhou', 'sz'],
    '恩施土家族苗族自治州': ['ess', 'esz', 'ens', 'enshi', 'es'],
    '仙桃市': ['xts', 'xiantao', 'xt'], '潜江市': ['qjs', 'qianjiang', 'qj'],
    '天门市': ['tms', 'tianmen', 'tm'], '神农架林区': ['snj', 'snjj', 'snlx'],
}


def get(url, referer=None, timeout=25):
    hdr = dict(H)
    if referer:
        hdr['Referer'] = referer
    try:
        r = requests.get(url, headers=hdr, timeout=timeout, verify=False, allow_redirects=True)
        if r.status_code != 200:
            return None
        r.encoding = r.apparent_encoding or 'utf-8'
        return r
    except Exception:
        return None


def cities_of(province):
    if not os.path.exists(DB):
        return []
    db = sqlite3.connect(DB)
    try:
        rows = db.execute(
            'select city_code,name,name_en from city where province_name=? and is_active=1',
            (province,)).fetchall()
    finally:
        db.close()
    return rows


def scan_hosted(province, base):
    """模式 A：扫省局集中托管目录。"""
    out = []
    rows = cities_of(province)
    for code, name, py in rows:
        cands = ABBR_CANDIDATES.get(name, [py.lower()])
        found = None
        for ab in cands:
            u = base + ab + '/'
            r = get(u, base)
            if not r:
                continue
            pdfs = re.findall(r'href="([^"]*' + re.escape(ab) + r'/[^"]*\.pdf)"', r.text)
            if pdfs:
                found = (ab, u, pdfs)
                break
        if found:
            ab, u, pdfs = found
            # 取标题含最新年份的那条
            best = None
            for p in pdfs:
                m = re.search(r'/(20\d{4})/', p)
                y = int(m.group(1)) if m else 0
                if best is None or y > best[0]:
                    best = (y, p)
            out.append((code, name, u, len(pdfs), best))
    return out


def scan_guide(province, urls):
    """模式 B：从省局指引页抽出各市年鉴在线查询网址。"""
    out = []
    for u in urls:
        r = get(u)
        if not r:
            continue
        t = r.text
        body = re.sub(r'<script.*?</script>', '', t, flags=re.S)
        body = re.sub(r'<style.*?</style>', '', body, flags=re.S)
        text = re.sub(r'<[^>]+>', '\n', body)
        lines = [x.strip() for x in text.split('\n') if x.strip()]
        # 形如 "XX统计年鉴" 后跟 "在线查询网址：<url>"
        for i, ln in enumerate(lines):
            if re.search(r'[\u4e00-\u9fa5]{2,4}统计年鉴$', ln) or re.search(r'[\u4e00-\u9fa5]{2,4}自治州统计年鉴$', ln):
                city = re.sub(r'统计年鉴$', '', ln)
                for j in range(i, min(i + 6, len(lines))):
                    m = re.search(r'在线查询网址[：:]\s*(\S+)', lines[j])
                    if m:
                        out.append((city, m.group(1)))
                        break
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--province')
    ap.add_argument('--all', action='store_true')
    ap.add_argument('--out', default='/tmp/prov_yearbook.txt')
    a = ap.parse_args()

    provs = []
    if a.all:
        db = sqlite3.connect(DB)
        provs = [r[0] for r in db.execute(
            'select distinct province_name from city where is_active=1')]
        db.close()
    else:
        provs = [a.province]

    lines = []
    for pv in provs:
        lines.append('\n' + '=' * 70)
        lines.append('### %s' % pv)
        if pv in HOSTED:
            lines.append('  [集中托管] %s' % HOSTED[pv])
            for code, name, u, n, best in scan_hosted(pv, HOSTED[pv]):
                y, p = best if best else (0, '')
                lines.append('  城 %s (%s)  PDF %d 个  最新 %s 年' % (name, code, n, y))
                lines.append('     栏目 %s' % u)
                lines.append('     PDF  %s' % p)
        if pv in GUIDE:
            lines.append('  [指引页]')
            for city, u in scan_guide(pv, GUIDE[pv]):
                lines.append('    %-12s %s' % (city, u))

    txt = '\n'.join(lines)
    with open(a.out, 'w', encoding='utf-8') as f:
        f.write(txt)
    print(txt)


if __name__ == '__main__':
    main()
