# -*- coding: utf-8 -*-
"""
统一网络出口。

职责：
  * 统一 UA / 超时 / 重试 / 指数退避
  * 原始响应落盘到 data/raw/（血缘：任何时候都能回答"当时拿到的原文是什么"）
  * 简单的同域限速，避免把免费源打挂
"""
import hashlib
import json
import os
import time
from datetime import datetime

import requests

from . import config

_SESSION = requests.Session()
_SESSION.headers.update({"User-Agent": config.USER_AGENT})

_last_hit = {}          # host -> 上次请求时间戳


def _throttle(url, min_interval):
    if min_interval <= 0:
        return
    host = url.split("/")[2] if "//" in url else url
    last = _last_hit.get(host)
    if last is not None:
        wait = min_interval - (time.time() - last)
        if wait > 0:
            time.sleep(wait)
    _last_hit[host] = time.time()


def get(url, params=None, min_interval=0.0, timeout=None, headers=None,
        accept_status=(200,), verify=True):
    """GET 并返回 requests.Response；失败抛最后一次异常。

    对 429（限流）单独加重退避——免费源经常用它做软配额，普通退避不足以恢复。
    """
    timeout = timeout or config.HTTP_TIMEOUT
    last_err = None
    for attempt in range(config.HTTP_RETRIES):
        _throttle(url, min_interval)
        try:
            r = _SESSION.get(url, params=params, timeout=timeout, headers=headers,
                             verify=verify)
            if r.status_code in accept_status:
                return r
            if r.status_code == 429:
                wait = 15.0 * (attempt + 1)
                print(f"    · 限流(429)，等待 {wait:.0f}s 后重试")
                time.sleep(wait)
            last_err = RuntimeError(f"HTTP {r.status_code} <- {url}")
        except Exception as e:                       # noqa: BLE001
            last_err = e
        if attempt < config.HTTP_RETRIES - 1:
            time.sleep(config.HTTP_BACKOFF * (2 ** attempt))
    raise last_err


def get_json(url, **kw):
    return get(url, **kw).json()


def post(url, data=None, min_interval=0.0, timeout=None, accept_status=(200,)):
    timeout = timeout or config.HTTP_TIMEOUT
    last_err = None
    for attempt in range(config.HTTP_RETRIES):
        _throttle(url, min_interval)
        try:
            r = _SESSION.post(url, data=data, timeout=timeout)
            if r.status_code in accept_status:
                return r
            last_err = RuntimeError(f"HTTP {r.status_code} <- {url}")
        except Exception as e:                       # noqa: BLE001
            last_err = e
        if attempt < config.HTTP_RETRIES - 1:
            time.sleep(config.HTTP_BACKOFF * (2 ** attempt))
    raise last_err


def snapshot(name, content, ext=None):
    """把原始响应写入 data/raw/，返回相对文件名（写进 source_ref 字段）。"""
    config.ensure_dirs()
    ext = ext or "json"
    stamp = datetime.now().strftime("%Y%m%d")
    fn = f"{name}_{stamp}.{ext}"
    path = os.path.join(config.RAW_DIR, fn)
    mode = "wb" if isinstance(content, (bytes, bytearray)) else "w"
    kwargs = {} if mode == "wb" else {"encoding": "utf-8"}
    with open(path, mode, **kwargs) as f:
        f.write(content)
    return fn


def snapshot_json(name, obj):
    return snapshot(name, json.dumps(obj, ensure_ascii=False), ext="json")


def sha1(text):
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]
