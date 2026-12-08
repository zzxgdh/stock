# 起飞策略选股复盘 · serve

自包含的「A股起飞策略」选股系统：数据抓取 → 特征/候选池 → 三大策略信号 → 网页复盘。

**代码进 Git，数据不进 Git**（数据由脚本下载到 `data/`，已被 `.gitignore` 忽略）。

---

## 1. 快速开始

```bash
git clone <你的仓库> && cd serve
pip install -r requirements.txt

python3 scripts/bootstrap.py --limit 200   # 先小样本跑通（几分钟）
# 或全量（3062 只，约 1~3 小时，取决于网络）
python3 scripts/bootstrap.py

bash run.sh                                # 打开 http://<IP>:8848/
```

---

## 2. 目录结构（逻辑 / 数据 分离）

```
serve/
├── core/                      ★ 处理逻辑（全部进 Git）
│   ├── paths.py               唯一的数据路径来源（data/ 统一布局）
│   ├── params.py              ★ 唯一的阈值/参数来源（策略/过滤/涨跌停规则）
│   ├── fetchers/              抓取层
│   │   ├── channel_*.py       行情通道：新浪/腾讯/东财/网易/baostock（自动切换）
│   │   ├── multi_fetcher.py   多源熔断调度
│   │   ├── stock_converter.py 代码/字段格式转换
│   │   ├── shares.py          历史流通股本(新浪) + enrich 单票任务
│   │   └── maps.py            股票列表/股本快照/板块题材/行业/龙虎榜
│   ├── enrich.py              日线 → 换手率/涨跌停/逐日流通市值
│   ├── candidates.py          2buy + 横盘 候选池特征
│   ├── support.py             涨停支撑法 候选池特征
│   ├── context.py             板块/题材/龙虎榜 上下文特征
│   ├── resonance.py           板块/行业 共振日序列
│   ├── rules.py               三大策略的选股规则（读 params）
│   ├── lowpos.py              低位/股性指标 (pos120 / gain15 / dd15)
│   ├── winrate.py             经验胜率（替代"分数"）
│   ├── signals.py             生成最终信号表
│   ├── export.py              最近一周 xlsx 导出
│   └── update.py              ★ 更新流水线
├── api/server.py              Flask（只做 HTTP，业务全在 core）
├── static/                    index.html / app.js / style.css / echarts.min.js
├── scripts/
│   ├── bootstrap.py           首次初始化数据
│   └── update.py              增量更新（手动/定时都调它）
├── data/                      ★ 所有数据（.gitignore，不进 Git）
│   ├── raw/a_stock_daily_all/ 原始日线 CSV（一只一个文件）
│   ├── raw/market_cap.csv     股本/市值快照
│   ├── raw/stock_list.txt     股票列表
│   ├── float_shares/          历史流通股本
│   ├── enriched/              日线+换手率+涨跌停+流通市值
│   ├── candidates/            cand_2buy / cand_sideways / cand_support
│   ├── maps/                  行业/板块/龙虎榜/共振日序列
│   ├── signals/               最终信号表
│   ├── exports/               recent_week.xlsx
│   ├── status/                update_status.json
│   └── logs/
├── run.sh / auto_update.sh
├── requirements.txt
└── .gitignore
```

**改逻辑只看两处**：阈值 → `core/params.py`；路径 → `core/paths.py`。

---

## 3. 更新流水线（`core/update.py`）

| 阶段 | 作用 | 大概耗时 |
|---|---|---|
| `bootstrap` | 首次全量：列表→行情→股本/enrich→映射→共振→候选池→信号→xlsx | 1~3 小时 |
| `raw` | 增量补最原始日线（只拉缺失日期；盘中跑会覆盖当天） | 1~3 分钟 |
| `enrich` | 补流通股本 → 换手率/涨跌停/逐日流通市值 | 股票数 × 0.3s |
| `maps` | 板块题材(东财)/行业(新浪)/龙虎榜(东财) | 1~5 分钟 |
| `resonance` | 板块/行业共振日序列 | ~1 分钟 |
| `candidates` | 只重算最近 45 个交易日的候选池并合并（`--full` 全量） | 2~5 分钟 |
| `signals` | 三大策略信号表（含低位过滤、胜率） | ~10 秒 |
| `xlsx` | 导出最近一周「原始 + 加工 + 信号」 | ~1 分钟 |

```bash
python3 scripts/update.py                                   # 全流程增量
python3 scripts/update.py --stages xlsx                     # 只导 xlsx
python3 scripts/update.py --stages candidates --full        # 候选池全量重算
python3 scripts/update.py --limit 100 --stages raw,enrich   # 调试
```

Python 里同一入口：

```python
from core import update
update.run(stages=["raw", "enrich", "candidates", "signals", "xlsx"])
```

---

## 4. 网页功能

- 顶部 4 个按钮：`🔥 今日推荐` + 三大策略（2buy 双杀 / 横盘 / 涨停支撑法）
- `🔄 更新数据`：后台跑上面流水线，页面 2 秒轮询进度，完成后自动刷新数据
- `⬇ 近一周xlsx`：下载最近一周原始/加工/信号三张表
- 网格：每个交易日一张卡；股票卡显示 档位 / 低位 / 行业 / 20日N板 / 胜率
- 点股票 → 全历史日K（信号日自动居中、成交量、MA5/10/20/60，tooltip 含周几/换手/当日流通市值）
- 档位筛选：`🔥仅高概率档` / 各子类型

## 5. 每日自动更新

内置调度：**工作日 15:40** 自动跑一次（`UPDATE_HOUR` / `UPDATE_MINUTE` / `AUTO_UPDATE=0` 可调）。
也可用 cron：

```bash
40 15 * * 1-5 /path/to/serve/auto_update.sh >> /path/to/serve/data/logs/cron.log 2>&1
```
（用 cron 时启动加 `AUTO_UPDATE=0`）

## 6. 接口

| 接口 | 说明 |
|---|---|
| `GET /api/strategies` | 三策略元信息 + 命中统计 |
| `GET /api/latest` | 今日推荐（三策略最近信号日各前3） |
| `GET /api/strategy_detail?strategy=` | 策略详情 / 逐年表现 |
| `GET /api/months?strategy=` / `GET /api/days?...` | 月份 / 每日信号 |
| `GET /api/kline?code=&date=&strategy=` | 个股K线 + 信号日指标 + 行业/板块 |
| `POST /api/update[?stages=...][&lookback=60]` | 触发更新（异步） |
| `GET /api/update/status` | 进度 / 日志 / 上次完成时间 |
| `GET /api/download/xlsx` | 下载近一周 xlsx |

## 7. 注意

- 需要外网：新浪(行情/股本)、腾讯(行情/股本)、东财(板块/龙虎榜)、网易、baostock(兜底)；`maps`/`lhb` 需要 `akshare`
- 生产用 gunicorn 请 **`-w 1`**（避免多进程同时跑更新）：`gunicorn -w 1 --threads 8 -b 0.0.0.0:8848 "api.server:app"`
- `data/` 体积参考：raw 949MB + enriched 838MB + candidates 446MB ≈ 2.2GB
- 只想给别人「只读」看：无需部署服务，另有一套纯静态演示包

## 8. 北交所 / 限流（2026-12 修复）

**北交所**：`43/83/87/88` 老段 + `920` 新段，统一由 `core/board.py` 判定：
- `convert_code("920000") → bj.920000`（之前错判成 `sh.`）
- 新浪/腾讯/新浪实时通道的 `bj` 前缀改为 `bj`（之前错写成 `sh`，导致全部取不到）
- 涨跌停按 **30%** 计算（之前 920 段被当主板 10%，会产生假涨停）

**行情源限流**：raw 阶段默认每次请求间隔 `RAW_SLEEP=0.15` 秒；被限流时调大：
```bash
RAW_SLEEP=1 python3 scripts/update.py --stages raw --workers 2
python3 scripts/update.py --stages raw --raw-sleep 1 --workers 2   # 等价写法
```
**非交易日不再空跑**：周末/节假日跑更新时，增量目标自动取最近工作日，
已是最新的股票直接 `skipped`，不会给全市场发一遍注定没数据的请求。

## 9. 小内存（1.8GB）增量支持（2026-12 重构）

**问题**：`cand_sideways` 有 220 万行 × 57 列，旧实现把全市场候选行堆在内存里，
峰值 4~9GB；`signals` 又整表读取 → 2GB 机器必然 OOM。

**改法**：
1. **候选池按年份分片**：`data/candidates/cand_sideways/2001.parquet … 2026.parquet`
   - 增量只重写「当年」那一片，历史片完全不碰
   - 读取时按「年份范围 + 列裁剪」精确取（`core/candstore.py`）
2. **扫描结果在子进程内就按 floor 过滤**，只回传需要的几十行
   （之前回传全历史行，数据堆在进程间管道里，峰值随股票数暴涨）
3. **`signals` 只读规则真正用到的 ~24 列**（原来读全部 57 列）

**实测（5584 只）**：

| 步骤 | 旧 | 新 |
|---|---|---|
| `candidates` 增量（45 日） | 4:04 / 3.24 GB | **0:51 / 672 MB** |
| `signals` 全量 | 2 GB+ | **10 s / ~0.9 GB** |
| `candidates --full` | 4~9 GB | 峰值 ≈ 单年份分片（0.5~1 GB） |

结果一致性：三个信号表与重构前**逐位一致**（287 / 9,886 / 2,207 条）；
分片总行数与旧单文件完全相等。

**首次迁移（只需一次，建议在大内存机器上跑）**：

```bash
python3 scripts/migrate_candidates.py --check    # 看现状
python3 scripts/migrate_candidates.py            # 切成按年份分片(原单文件保留)
# 确认无误后可删旧单文件省 550MB:  rm data/candidates/cand_*.parquet
```

> 迁移要把旧的单文件整块解压，峰值约 1.4GB（旧 parquet 只有一个 row group）。
> 迁移完把分片目录一起传给小内存服务器即可，服务器上不需要再迁移。

**1.8GB 服务器的日常更新**：

```bash
export RESONANCE_BATCH=200                       # 共振分批更省内存
python3 scripts/update.py                        # raw+enrich+candidates+signals+xlsx
```



## 10. 每日日志 & raw 提速（2026-12）

**每日日志**：每次更新写到 `data/logs/update_YYYYMMDD.log`（同时打印终端），保留最近 60 天；
失败清单单独存 `data/logs/raw_failed_YYYYMMDD.txt`。

```bash
ls data/logs/
tail -50 data/logs/update_$(date +%Y%m%d).log      # 今天
grep -E '完成|失败' data/logs/update_2026*.log     # 最近几天结果
```

**raw 提速（关键）**：新增批量实时通道 `core/fetchers/batch_spot.py`
- 逐只请求：5584 次 → 20 分钟，而且必被新浪/东财限流（日志里一片「所有数据源均失败」）
- 批量请求：一次 300 只 → **5581 只只需 5 秒**（实测 0.9 ms/只）
- 只在**收盘后 15:05 之后**启用（避免把盘中未完成的 bar 写进历史）
- 空文件（要拉全历史）和批量漏掉的，自动回落逐只通道，并**重试 3 轮**（间隔递增）

**enrich 提速**：线程数由写死 8 改为 `min(32, CPU核数×4)`（I/O 密集）。

典型日更耗时（5584 只）：

| 阶段 | 旧 | 新 |
|---|---|---|
| raw | 15~25 分钟（且常失败） | **3~8 秒** |
| enrich | 15~25 分钟 | 8~15 分钟 |
| resonance | 4~8 分钟 | 4~8 分钟 |
| candidates | 2~4 分钟 | 2~4 分钟 |
| signals / xlsx | 2~3 分钟 | 2~3 分钟 |
| **合计** | **40~65 分钟** | **20~35 分钟** |

> 想更快: 日常可以只跑 `--stages raw,enrich,signals`（跳过 candidates/resonance/xlsx），约 10~20 分钟。

## 11. 盘中/中断更新的处理（2026-12）

**问题**：盘中点更新 → 把当天未收盘的 K 线写进原始 CSV → 收盘后再跑会"跳过"，脏数据永久留存。

**现在的行为**：

| 情况 | 处理 |
|---|---|
| 未收盘（<15:05）跑 | 目标日自动退到**上一交易日**，不写今天；逐只通道也只接受 `date <= 目标日` |
| 收盘后跑 | 对"已有今天"的文件用批量接口的**收盘最终值覆盖末行**（内容相同则不写） |
| 文件里有晚于目标日的行 | 自动 `_cut_tail` 删掉再补 |
| 上次更新被 Ctrl-C 打断留下半截行 | 自动识别（字段数不足）→ 删掉残行，避免被当成空文件全量重拉 |

日志会显示：`[raw] 完成: 追加 x / 校正 y / 清理 z / 失败 n`

**历史遗留：raw CSV 里重复日期的行**（历史上 raw 被重复执行过）

```bash
python3 scripts/dedupe_raw.py --check    # 看有多少
python3 scripts/dedupe_raw.py            # 清理（保留每天最后一条，保留原 mtime 不触发重算）
```
实测：5584 只里 3060 只有重复，一次清掉 19400 行。
