# -*- coding: utf-8 -*-
"""运行配置：路径、网络、城市范围。"""
import os

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE, "data")
RAW_DIR = os.path.join(DATA_DIR, "raw")
DB_PATH = os.path.join(DATA_DIR, "citydata.db")
SCHEMA_PATH = os.path.join(BASE, "schema.sql")

# 网络
USER_AGENT = "ChinaCityData/0.1 (open-data aggregation; contact: local)"
HTTP_TIMEOUT = 90
HTTP_RETRIES = 3
HTTP_BACKOFF = 3.0            # 秒，指数退避基数

# 城市范围
#   seed = config 内置的入境游高频目的地 20 城（含精确坐标与 OSM 名称）
#   all  = 全国地级市（从民政部区划表导入，坐标经 Open-Meteo 地理编码解析）
DEFAULT_SCOPE = "seed"

# 全量模式下的地理编码节流（Open-Meteo Geocoding 免费档，礼貌起见）
GEOCODE_GAP = 0.35


def ensure_dirs():
    os.makedirs(DATA_DIR, exist_ok=True)
    os.makedirs(RAW_DIR, exist_ok=True)
