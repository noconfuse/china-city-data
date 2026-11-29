# china-city-data · 中国城市数据服务

面向"数据服务方"定位建立的中国城市数据仓库。上游全部使用**免费公开源**，
下游可对接 API 售卖或热力图/选城产品（该决策可后置）。

- 技术方案与选型论证 → [`TECH_DESIGN.md`](TECH_DESIGN.md)
- 数据模型 DDL → [`schema.sql`](schema.sql)
- 数据源登记与指标字典 → [`ccd/registry.py`](ccd/registry.py)
- **数据运维手册**（质量评估 / 更新节律 / 数据源替代预案）→ [`DATA_OPS.md`](DATA_OPS.md)

---

## 快速开始

```bash
# 依赖：requests（已是环境内置）
python bootstrap.py                 # 一次性全量初始化（默认 20 城种子）
python bootstrap.py --scope all     # 全量 337 个地级市（约 20 分钟，含坐标解析）
python update.py --status           # 查看各数据集到期情况与期号滞后
python update.py                    # 增量更新（只跑到期且期号确实落后的数据集）
python update.py --dry-run          # 只打印将执行什么
python probe.py                     # 数据源健康探测（独立于采集，用于第一时间发现源挂了）
```

库文件生成在 `data/citydata.db`，可直接用任何 SQLite 客户端打开。

### 生成网页（城市数据地图）

```bash
python export_web.py                   # 导出 337 城 × 29 指标 → web/data.json
python ../web/build_site.py            # 注入模板 → ../city-atlas.html（自包含单文件）

# 预览（必须走 http，腾讯地图拒绝 file:// 协议）
python ../web/serve.py                 # 自动开浏览器；或在 Finder 里双击「启动网站.command」
```

网页是单文件、数据内联，不依赖后端。`export_web.py` 里有指标白名单与排除规则，
新增指标会自动进页面。

**地图与 key**：底图用腾讯地图 GL JS（持牌服务商，自带审图号 GS(2026)1190号）。
正式 key 已填在 `web/template.html` 顶部的 `var MAP_KEY`，上线前需到
<https://lbs.qq.com> 把站点域名加进白名单，否则换域名会重新报「鉴权失败」。
底图的暗色化是对瓦片 canvas 做 CSS 反色，不需要腾讯的付费自定义样式。

### 双语与币种

页面内建中/英双语，右上角 `中 | EN` 切换，选择记在 `localStorage`。

- **语言不只是翻 UI**：指标名（`metric.name_en`）、单位、数据期号、来源、口径警示
  全部由 `export_web.py` 从数据层输出两套，前端只负责挑字段。新增指标必须同时
  登记 `name_zh` 与 `name_en`，否则英文界面会退化成中文。
- **城市英文名不是拼音**：`ccd/names_en.py` 有一张人工修正表 ——
  Urumqi 不是 Wulumuqi、Lhasa 不是 Lasa、Kashgar 不是 Kashi、Hohhot 不是 Huhehaote；
  其余按 GB/T 28039 自动转写（含 Xi'an / Tai'an / Lu'an 这类隔音符号）。
  结果已回填到 `city.name_en` / `city.province_en`，卖 API 时同样需要。
- **币种**：库里 cost/salary 一律 USD（Numbeo 原口径），**存储层不做换算**。
  中文界面按 `meta.fx.usdCny` 折算成人民币，英文界面显示原始美元。
  汇率由 `export_web.py` 缓存到 `data/fx.json`（取不到就沿用上次值并标 `stale`），
  也可 `--fx 7.1` 手工指定。**换汇率不需要重跑采集**，只重跑导出与构建。
- 色阶、排名、中位数一律用原始值计算 —— 换算只是线性缩放，不改变相对顺序。

### 两套皮肤（深色 / 浅色）

顶栏 `浅色 / 深色` 一键切换，选择同样记在 `localStorage.ccd_theme`，
并由 `<head>` 里的守卫脚本在首帧之前写进 `<html data-theme>`（避免闪一下深色再变浅）。

- **浅色不是"把背景刷白"**：深色靠发光编码强度，浅色靠浓度，所以色阶方向翻转。
  两套色阶都在 JS 里（`RAMPS.dark` / `RAMPS.light`），共用同一条色相路径
  （青 → 蓝 → 紫 → 洋红），换皮肤不改变任何数字与排序。
- **两处必须同时改**：CSS 变量覆盖 DOM，`RAMPS` + `ink()` 覆盖 canvas。
  气泡点、地图地名都是 canvas 位图，CSS 变量管不到它们 ——
  切换时会走 `selectMetric()` 整体重绘（并保留"展开全部"的展开状态）。
- **颜色不许写死在组件里**：`:root` 里有一组 `--txt-*` / `--wash*` / `--track*` /
  `--overlay` / `--map-filter` 之类令牌，浅色块只覆盖令牌。新增组件若直接用
  `rgba(255,255,255,.05)` 这类值，浅色下会直接消失 —— 这是唯一容易踩的坑。
- **底图**：深色是对瓦片 canvas 反色（`--map-filter`），浅色只轻微降饱和。
  实测标记与瓦片是两个合成层，调滤镜只影响底图，不会把数据色一起去饱和。
- 审图号与版权标识在两套皮肤下都必须清晰可读（合规红线）：深色强制浅灰字 + 描边，
  浅色还原深灰字。

### 关于为什么没有热力视图

页面曾有「气泡 / 热力」双模式，2026-10-17 移除热力。原因不是做得不够好看：

1. **语义错配**。热力图编码的是"密度"——事件在空间上的连续分布。而本项目的每一个值
   都是**离散行政区的标量**（这个城市的均温、这个城市的租金）。要让离散点看起来连续，
   必须做核加权插值，于是**两个城市之间的颜色不代表任何地方的数据，是算法造出来的**。
   这一层与"数据说明里逐条标来源、标期号、标口径"的产品主张直接冲突。
2. **双重编码互相打架**。原实现里光斑半径随值增大、透明度也随值增大。人眼对面积最
   敏感，于是"谁的值高"退化成"谁的光斑大"，而密集区里半径差异被相邻光斑淹没。
   气泡只用一个变量（圆点大小）加颜色，判别反而更准。
3. **两头都不成立**。19 城指标（生活成本/收入，29 项里占 15 项）→ 只剩十几团孤立雾，
   像泼翻的水彩；337 城指标（气候/区位）→ 东中部连成一片，省界被吃掉，
   "南方热、北方冷"这个本该一眼看出的规律反而模糊。实测同一份年平均气温数据，
   气泡能读出规律、热力读不出。

若将来确实需要第二视图，正确形态是分级设色（choropleth，按行政区填色）。但那需要
地级市边界数据，且自绘行政边界在合规上要谨慎——成本远高于收益，暂不做。

### 常用参数

| 脚本 | 参数 | 说明 |
|------|------|------|
| `bootstrap.py` | `--scope seed\|all` | `seed`=内置 20 城；`all`=全国地级市（首次需地理编码） |
| | `--only X` / `--skip X` | 只跑 / 跳过某数据集（可重复） |
| | `--db PATH` | 指定库文件 |
| `update.py` | `--force` | 忽略到期判断，强制执行 |
| | `--job X` | 只更新指定数据集 |
| | `--status` / `--dry-run` | 只看状态 / 只看计划 |
| `probe.py` | `--critical` | 只探关键源 |
| | `--json` | 机器可读输出（供监控消费） |

`probe.py` 退出码：`0` 全部正常 · `1` 抖动或非关键源故障 · `2` 关键源故障（应告警） · `3` 本机链路异常（结论不可信）

---

## 目录结构

```
china-city-data/
├── schema.sql                 DDL：4 维表 + 1 事实长表 + 留痕/日志/游标 + 4 视图
├── bootstrap.py               全量初始化脚本
├── update.py                  增量更新脚本（按 cadence 到期 + 期号新鲜度两道闸）
├── probe.py                   数据源健康探针（独立于采集）
├── check_cost.py              成本可信度复查（只读，三判据 + 指标级能级相关）
├── backfill_tiers.py          写入 337 城能级分级（幂等，--dry-run 看差异）
├── selftest.py                调度语义回归测试（67 项断言 / 12 组）
├── TECH_DESIGN.md             技术方案（选型论证、模型说明、路线图）
├── DATA_OPS.md                数据运维手册（质量评估 / 调度节律 / 源替代预案）
├── ccd/
│   ├── config.py              路径 / 网络 / 城市范围配置
│   ├── registry.py            ★ 数据字典：source + metric + job
│   ├── tiers.py               2025 官方 337 城能级分级 + 内部排名
│   ├── freshness.py           期号新鲜度：数据还新就不抓（见 DATA_OPS 2.6）
│   ├── db.py                  存储层：建表、幂等 upsert、留痕、血缘、导出
│   ├── net.py                 统一网络出口：重试、限速、原文快照
│   ├── cities.py              城市维表构建（含地理编码）
│   ├── models.py              Obs / CityIn 数据单元
│   └── collectors/            可插拔采集器
│       ├── admin.py           行政区划（维表）
│       ├── housing.py         70 城房价指数
│       ├── climate.py         气候（多年平均）
│       ├── air.py             空气质量
│       ├── cost.py            生活成本/房租/薪酬
│       ├── poi.py             餐饮住宿景点 POI
│       └── proximity.py       区位与空间关系（派生）
└── data/
    ├── citydata.db            生成的库
    └── raw/                   原始响应快照（血缘：可回答"当时的原文是什么"）
```

---

## 已接入的维度

当前库规模：**337 城 / 72,760 行**（2026-10-17 全量实测）。

| 数据集 | 指标数 | 覆盖城 | 上游来源 | 更新频率 | 许可 / 商用 | 交付状态 |
|--------|-------|-------|---------|---------|------------|-----------|
| admin | 维表 | 337 | modood 行政区划（MIT） | 静态 | ✅ 可商用 | — |
| housing | 4 | 70 | 国家统计局 70 城房价指数（开源清洗） | 月度 | ⚠️ 有条件 | `partial` |
| climate | 8 | **337** | Open-Meteo 历史再分析（ERA5） | 年度（10 年窗口滚动） | ⚠️ 需署名 | `ok` |
| air | 4 | 337 | Open-Meteo / CAMS | 周度 | ⚠️ **中国区绝对值偏高** | `blocked` |
| cost | 17 | **19** | Numbeo 口径第三方数据集 | 季度（快照） | ⚠️ 需署名 | `blocked` |
| salary | 1 | 19 | 同上 | 季度（快照） | ⚠️ 需署名 | `partial` |
| poi | 7 | 20 | OpenStreetMap Overpass（ODbL） | 季度 | ⚠️ **覆盖失真** | `blocked` |
| proximity | 3 | **337** | 平台派生（大圆距离） | 静态 | ✅ 自有 | `ok` |

共 **44 个指标注册**。另有 4 个计划指标见 `registry.py` 的 `PLANNED_METRICS_V11`。
`交付状态` 取自 `v_dataset_health.delivery_status`（`blocked` 含 low 置信行，不可对外；`partial` 覆盖不满，须标缺口）。

**真正能全量交付的只有 climate 与 proximity 两维。** 物价这一最核心的决策依据覆盖
90/337 城（27%）—— 已是当前免费源的上限，且只可作量级参考，详见 `DATA_OPS.md` §0.5 与 §1.6。

---

## 数据质量分级

每条观测都带 `confidence`，写入时由采集器判定，可在 `v_metric_health` / `v_dataset_health` 中聚合查看：

| 级别 | 含义 | 当前行数 |
|------|------|---------|
| `high` | 权威来源、口径明确 | 70,850 |
| `medium` | 众包或覆盖不完整（房价指数、生活成本） | 266 |
| `low` | **已知系统性偏差，不可直接对外** | **1,625** |
| `estimated` | 派生推算，附公式（房租收入比、区位距离） | 19 |

`low` 的 1,625 行来自三处：空气质量（1,348 行，CAMS 中国区偏高）+ POI（140 行，
OSM 覆盖与城市规模脱节）+ 生活成本交通字段（137 行，上游字段错位）。

---

## 扩展一个新维度

1. `ccd/registry.py`：登记 `Source` 与 `Metric`（口径、单位、cadence、许可）
2. 新建 `ccd/collectors/<name>.py`，实现 `collect(ctx) -> list[Obs]`
3. `ccd/collectors/__init__.py`：`COLLECTORS` 加一行

**不用改** schema、db 层、bootstrap。落库、去重、留痕、血缘全部自动获得。

```python
# ccd/collectors/demo.py
from ..models import Obs

def collect(ctx):
    return [Obs(c.city_code, "climate.temp_annual_avg", "2025", 17.4,
                confidence="high", source_ref="demo.csv")
            for c in ctx.cities]
```

---

## 已知约束（刻意保留，未做插补）

- **房价指数只覆盖 70 城样本**：非样本城市明确留空，不用邻近城市插补。
- **生活成本数据集只匹配到 90 城**：上游 104 个中国城市条目，去掉县级市、旧称与同名歧义后
  剩 91 城，其中 90 城至少有一项有值；其余 247 城留空。**不插补。**
- **空气质量绝对值不可用**：CAMS 在中国区系统性偏高，全部 1,348 行标 `confidence=low`，不进前端。
- **城市活力（POI）不可用**：OSM 中国的 POI 数量与城市规模脱节（郑州 102 家餐厅 vs 桂林 249 家、
  邯郸 0 家），度量的是志愿者活跃度。全部降 `low` 并排除出前端，待换腾讯位置服务。
- **生活成本交通字段不可用**：上游该区段疑似字段错位（月票低于单程票、量级偏离现实一个数量级），
  3 个指标标 `low`；该数据集仅在餐饮/房租/薪酬三组字段上可用。详见 `DATA_OPS.md` §1.5。
- **坐标来源**：20 个种子城为人工校准；其余 317 城取 OSM 行政区 relation 的驻地点
  （`admin_centre` 优先）。**不能用 bbox 中心** —— OSM 中国区部分市界数据错误
  （拉萨北界被算到 36.34°N），中心会偏数百公里。详见 `DATA_OPS.md` §0.2。
- **气候为网格再分析值**：取城市中心点，与城区实际体感存在偏差。
- **Open-Meteo 需批量请求**：该 API 有按小时的配额，逐城请求 337 城会长时间 429；
  climate/air 采集器均按 50 城一批请求。详见 `DATA_OPS.md` §0.3。
- **POI 采集慢**：受 Overpass 单 IP 限流约束，约 12 秒/城（全量约 4 小时），支持断点续跑；
  但如上述，全量产出不可用，故不建议全量跑。
- **GitHub 托管源存在共用脆弱链路**：房价与生活成本两个源都走 `raw.githubusercontent.com`，
  该链路会间歇性整体超时（实测同刻 raw 25 秒无响应 / jsDelivr 0.46 秒成功）。
  相关采集器与区划表下载均已改为 **jsDelivr 镜像优先 → raw 回退**。
