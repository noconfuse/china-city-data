# 中国城市数据平台

面向「想了解一座陌生城市」的普通读者：把全国地级市的生活面向（吃、住、行）做成可比的数据视图。中英双语。

核心价值在**数据层**——一套带完整来源血缘、双口径严格隔离的城市居民消费支出数据集。

**在线站点**：https://china-city-data.pages.dev

![居民人均消费支出地图与城市排名](docs/screenshot-spend.png)

*居民人均消费支出：地图、城市排名与口径说明。图中 106 城有全体居民口径数据。*

## 当前覆盖

以数据库实测为准（2026-11-29）：

| 项目 | 数值 |
|---|---:|
| 城市总数 | 337 |
| 至少有一套八类数据 | **209 城（62%）** |
| 全体居民口径 `spend.*` | 106 城 |
| 城镇居民口径 `spend_urban.*` | 201 城 |
| 双口径齐全 | 98 城 |
| 仅全体 / 仅城镇 | 8 / 103 城 |
| 两口径都没有 | 128 城 |
| 数据行 | 82,696 |
| 对外指标 | 30 |
| 自检 | 98 项全部通过 |

## 口径与质量约定

项目最看重的不是覆盖率，而是**每一个数字都能回到官方发布物**：

- 双口径隔离：`spend.*` 是全体居民，`spend_urban.*` 是城镇居民，禁止混用、加权或互相推算
- 不插补、不推算：恩格尔系数 × 总支出反推食品支出属于红线禁止
- 四重校验：八项和 ≈ 总支出、构成比反算、收入四项 ≈ 可支配收入、与同城同年公报对撞
- 付费源一律否决，只采信法定主动公开政府页

![城市详情：八类消费支出构成](docs/screenshot-detail.png)

*城市详情面板：八类消费支出逐项金额，竖线为全部城市在该项上的中位数。*

## 目录结构

```
.
├── china-city-data/           # 数据层（Python）
│   ├── data/
│   │   ├── citydata.db             # 预构建数据库（337 城 / 82,696 行）
│   │   ├── spend_seed.json         # 全体居民口径种子（106 城）
│   │   └── spend_urban_seed.json   # 城镇居民口径种子（203 条）
│   ├── atlas/cities/          # 337 份城市档案 JSON
│   ├── import_spend.py        # 种子 → SQLite，按口径写入
│   ├── selftest.py            # 98 项语义自检（在临时副本上运行）
│   ├── export_web.py          # SQLite → web/data.json
│   ├── ccd/                   # 指标字典、城市表、分级、工具
│   └── tools/                 # 年鉴检索与 OCR 辅助脚本
├── web/
│   ├── data.json              # 站点用数据（337 城 / 30 指标）
│   ├── template.html          # 站点模板
│   └── serve.py               # 本地预览服务
├── city-atlas.html            # 自包含单文件站点（数据已内联）
├── docs/                      # 站点截图（README 用图）
├── evidence-samples/          # 少量关键表渲染图，供核验示例
├── SOURCES.md                 # 按城市汇总的来源清单
├── NOTICE.md                  # 数据来源与第三方声明
├── DATA_LICENSE.md            # 数据授权（CC BY 4.0）
└── LICENSE                    # 代码授权（MIT）
```

## 快速开始

### 看站点

1. 到 [腾讯位置服务控制台](https://lbs.qq.com/dev/console/key/manage) 申请 key，配置域名白名单（本地填 `127.0.0.1` / `localhost`）。
2. 把 `city-atlas.html` 和 `web/template.html` 里的 `YOUR_TENCENT_MAP_KEY` 换成你的 key。
3. 启动本地服务：

```bash
python3 web/serve.py          # http://127.0.0.1:8080/city-atlas.html
```

不配 key 也能打开，只是不显示底图，表格和排名正常。

### 校验与重建数据

```bash
cd china-city-data
python3 selftest.py           # 98 项自检
python3 import_spend.py       # 两份种子 → citydata.db
python3 export_web.py         # 导出 ../web/data.json
```

Python 依赖：`requests`；其余为标准库。

## 许可证

- **代码**：MIT — 见 [LICENSE](LICENSE)
- **数据**：CC BY 4.0 — 见 [DATA_LICENSE.md](DATA_LICENSE.md)，再发布请保留署名和 `source_ref`

原始统计数据的版权归各发布机构所有；本项目只做结构化整理，不分发整本年鉴 PDF。
详见 [NOTICE.md](NOTICE.md)。
