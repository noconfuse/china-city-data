# -*- coding: utf-8 -*-
"""采集器返回的统一数据单元。"""
from dataclasses import dataclass


@dataclass
class Obs:
    """一条观测值（城市 × 指标 × 期）。

    采集器只负责产出 Obs 列表，落库、去重、留痕、血缘全部交给 db 层，
    这样新增维度时不需要碰任何存储代码。
    """
    city_code: str
    metric_code: str
    period: str
    value: float = None
    value_text: str = None
    unit: str = None            # 留空则取 metric 字典里的单位
    confidence: str = "high"    # high / medium / low / estimated
    source_ref: str = None      # 原始文件或 URL


@dataclass
class CityIn:
    """城市维表输入视图（采集器可见的全部城市属性）。"""
    city_code: str
    name: str
    full_name: str = None
    province_code: str = None
    province_name: str = None
    region: str = None
    tier: str = None
    lat: float = None
    lon: float = None
    geo_source: str = None
    osm_name: str = None
    osm_admin_level: str = None
    is_municipality: int = 0
