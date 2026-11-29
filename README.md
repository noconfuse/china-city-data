# 中国城市数据平台

面向「想了解一座陌生城市」的普通读者：把全国地级市的生活面向（吃、住、行）做成可比的数据视图。中英双语，中文按人民币、英文按美元展示。

核心价值在**数据层**——一套带完整来源血缘、双口径严格隔离的城市居民消费支出数据集；网站只是它的第一个消费者。

**在线站点**：https://china-city-data.pages.dev （Cloudflare Pages，`main` 分支每次推送自动部署）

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

缺口 128 城的成因已逐城核查：绝大多数城市的公开年鉴只有「城镇居民 / 农村居民」两套八类表，不单独编「全体居民」八类表；少数城市只发收支总额或消费增速。这类情况记为**官方体例不发布**，不是数据缺失待补。

## 口径与质量约定

项目最看重的不是覆盖率，而是**每一个数字都能回到官方发布物**：

- 双口径隔离：`spend.*` 是全体居民，`spend_urban.*` 是城镇居民，禁止混用、加权或互相推算
- 不插补、不推算：恩格尔系数 × 总支出反推食品支出属于红线禁止
- 四重校验：八项和 ≈ 总支出、构成比反算、收入四项 ≈ 可支配收入、与同城同年公报对撞
- 付费源一律否决，只采信法定主动公开政府页
- "搜不到" ≠ "没有"；只有核实体例不发布才记否证

完整判据见 `china-city-data/DATA_OPS.md` 与 `SOURCE_SURVEY_SPEND.md`。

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

地图必须在 http(s) 下加载，直接双击 HTML 是看不到地图的。

1. 到 [腾讯位置服务控制台](https://lbs.qq.com/dev/console/key/manage) 申请一个 WebServiceKey，
   并给该 key 配置允许的域名（本地开发填 `127.0.0.1` / `localhost`）。
2. 把 `city-atlas.html` 和 `web/template.html` 里的 `YOUR_TENCENT_MAP_KEY`
   替换成你自己的 key。
3. 启动本地服务：

```bash
python3 web/serve.py          # 打开 http://127.0.0.1:8080/city-atlas.html
```

不配 key 也能打开页面，只是地图底图不显示，数据表格和排名正常可用。

### 校验与重建数据

发布包已包含预构建的 `china-city-data/data/citydata.db`，直接跑自检即可：

```bash
cd china-city-data
python3 selftest.py           # 98 项自检，在临时副本上运行，不碰真实库
```

消费支出部分可以完全离线重建（需要先有 `city` 维表，故用预构建库作底）：

```bash
python3 import_spend.py       # 两份种子 → citydata.db，按口径隔离写入
python3 export_web.py         # 导出 ../web/data.json
```

其他维度（气候、空气、位置等）依赖 `bootstrap.py` 从官方接口采集，
需要联网且耗时较长；这些维度已包含在预构建库中，通常无需重采。

Python 依赖：`requests`（采集脚本用）；其余为标准库。

### 自动部署到 Cloudflare Pages

仓库已带 `wrangler.toml`，构建目录为 `dist/`，构建命令为 `node build.js`。
在 Cloudflare Dashboard → **Workers & Pages** → **Create** → **Pages** → **Connect to Git**
选择本仓库，`Build command` 填 `node build.js`，`Build output directory` 填 `dist`。

地图 key 不放在仓库里：在 Cloudflare 项目的 **Settings → Variables & Secrets**
添加名为 `MAP_KEY` 的 Secret，值为腾讯位置服务 JavaScript API GL 的 key。
还需在腾讯位置控制台给该 key 的域名白名单加入 Pages 域名（如
`china-city-data.pages.dev`）以及你后续绑定的自定义域名。

本地模拟云端构建：

```bash
MAP_KEY=你的key node build.js   # 生成 dist/
python3 -m http.server 8080 --directory dist
```

日常更新站点**不需要手动跑脚本**：推送到 `main` 后 Cloudflare 自动构建部署。

如果暂时没有 GitHub 自动部署，或想手动上传一次：

```bash
MAP_KEY=你的key ./deploy.sh
```

脚本会先跑 `node build.js`，再用 Wrangler 上传 `dist/` 到 `china-city-data` 项目
（首次使用需先 `npx wrangler login`）。`MAP_KEY` 必须作为环境变量提供，不写进仓库。

> 地图需要浏览器支持 WebGL2。WorkBuddy 内置预览窗口和禁用硬件加速的浏览器可能
> 无法满足，此时页面会给出明确提示；请用系统 Chrome / Edge 打开线上地址，
> 数据表格与排名不受影响。

## 许可证

- **代码**：MIT — 见 [LICENSE](LICENSE)
- **数据**：CC BY 4.0 — 见 [DATA_LICENSE.md](DATA_LICENSE.md)，再发布请保留署名和 `source_ref`

原始统计数据的版权归各发布机构所有；本项目只做结构化整理，不分发整本年鉴 PDF。
详见 [NOTICE.md](NOTICE.md)。
