# 流水线四阶段详细文档

Opportunity Finder 的核心流水线由 4 个阶段组成，每个阶段产出下一阶段的输入。
流水线有状态，支持断点续跑——所有中间结果实时持久化到磁盘。

---

## 整体数据流

```
seeds (root_words 活跃词)
  │
  ▼
[Stage 1: SCAN]  ─── query_trends 7d related_queries ───►  候选词列表
  │                                                          (去重 top 50)
  ▼
[Stage 2: PROFILE] ── 5y年龄 + 7d链式 + keyword_planner ──► 完整画像
  │
  ▼
[Stage 3: SCORE]  ─── 本地计算，无 MCP 调用 ─────────────►  评分+排名
  │
  ▼
[Stage 4: REPORT] ─── 本地渲染 Markdown ─────────────────►  report.md
```

---

## Stage 1: SCAN（种子扫描）

### 目的

从每个种子词出发，通过 Google Trends 7 天 related_queries 提取 rising/breakout 候选词。

### 种子词来源

**必须使用 root_words 中的新兴词**，而非大品类词。

| 正确用法 | 错误用法 |
|----------|----------|
| `vibe coding`（新兴概念） | `AI tool`（大品类，只出老面孔） |
| `openclaw`（新产品名） | `free app`（太宽泛，噪音大） |
| `clarity bubble`（新兴品牌） | `software`（无差异化信号） |

种子词来源代码：

```python
# 自动从 seo-toolkit root_words 加载
seeds = get_active_seeds()  # ~/.config/seo-toolkit/root_words.json 中 status="active" 的词
```

也可手动指定：`python scripts/pipeline.py create --seeds "vibe coding,openclaw"`

### MCP 调用

每个种子词发起 1 次 MCP 调用：

```python
mcp__google-trends__query_trends(
    keywords=["vibe coding"],
    timeframe="7d",
    geo="us",
    data_type="related_queries"
)
```

- 工具名：`mcp__google-trends__query_trends`（端口 7789，Chrome 扩展桥接）
- `timeframe="7d"` 捕捉最近一周的热度变化
- `data_type="related_queries"` 返回 top + rising 两个列表

### 结果处理：extract_rising_keywords

`process_scan_result(seed, data)` 处理逻辑：

1. **提取 rising 列表**：调用 `extract_rising_keywords(data, min_value=0)` 提取所有 rising 词
   - 每个 rising 词包含 `query`（关键词文本）和 `value`（上升幅度）
   - `value >= 5000` 标记为 Breakout（`is_breakout=True`）
   - 按 value 降序排列

2. **从 top queries 补充 seeking 信号**：扫描 top 列表中包含以下模式的查询：
   - `how to`、`best`、`tool`、`app`、`free`、`alternative`
   - 这些词反映用户在寻找方案，是需求空白的直接证据

3. **输出格式**：每个候选词包含 `{keyword, source_seed, rising_value, is_breakout}`

### 去重：deduplicate_candidates

所有种子的候选词汇总后执行去重：

```python
deduped = deduplicate_candidates(all_candidates, max_count=50)
```

去重规则：
- **按小写+去首尾空格归一化**：`"Clarity Bubble"` 和 `"clarity bubble"` 视为同一个
- **保留 rising_value 最高的版本**：同一词从不同种子被发现时，取 value 最大的
- **排序策略**：Breakout 词优先，其次按 value 降序
- **截断上限**：默认取 top 50，避免后续画像阶段 MCP 调用过多

### 状态持久化

```
~/.config/opportunity-finder/runs/{run_id}/
  ├── scan_progress.json          # {seed: {candidates_found, processed_at}}
  ├── all_scan_candidates.json    # 去重前的全部候选词
  └── candidates.json             # 去重后的 top 50（Stage 2 输入）
```

- 每处理完一个种子就更新 `scan_progress.json`
- 中断重启时，已处理的种子会被跳过（`remaining = seeds - scan_progress.keys()`）
- 所有种子处理完后自动触发去重，写入 `candidates.json`

---

## Stage 2: PROFILE（画像）

### 目的

对 Stage 1 筛出的每个候选词，收集三维数据：年龄、品牌/需求信号、搜索量+竞争。

### 三类 MCP 调用

每个候选词需要 2 次 query_trends + 1 次 keyword_planner（批量），总共生成的调用计划：

#### 2.1 五年年龄检测（age_check）

```python
mcp__google-trends__query_trends(
    keywords=["候选词"],
    timeframe="5y",
    geo="us",
    data_type="interest_over_time"
)
```

目的：
- 判断该词**何时首次出现**在 Google Trends 中
- 计算 `age_days`（从首次非零数据点到今天的天数）
- 分析 `growth_pattern`（增长形态）

增长形态分类（`classify_growth_pattern`）：

| 形态 | 判断条件 | 含义 |
|------|----------|------|
| `sustained_rise` | 近期/早期均值比 > 1.1 | 持续上升，健康 |
| `accelerating` | 近期/早期均值比 > 1.5 | 加速增长 |
| `plateau` | 近期/早期均值比 0.85~1.1 | 平台期 |
| `spike` | 当前值 < 历史峰值 30% | 尖峰已过 |
| `declining` | 近期/早期均值比 < 0.85 | 下降趋势 |

算法使用最近 4 个数据点 vs 之前 8 个数据点的均值对比。

#### 2.2 链式探索（chain_explore）— 品牌检测

```python
mcp__google-trends__query_trends(
    keywords=["候选词"],
    timeframe="7d",
    geo="us",
    data_type="related_queries"
)
```

这是**最关键的信号检测步骤**。通过分析候选词自身的 related queries 来判断它是品牌还是需求。

**品牌信号模式**（`BRAND_SUFFIXES`）——如果 related queries 中包含这些后缀，说明已有产品：

```
login / sign in / signup          → 有用户在登录
pricing / price / cost            → 有定价页
download / install                → 有可下载产品
review / reviews                  → 有用户评价
coupon / discount / promo         → 有促销活动
alternative / alternatives        → 用户在找替代品
vs                                → 用户在做对比
not working / down                → 有用户遇到故障
cancel / refund                   → 有付费用户在退款
```

**需求寻找信号模式**（`SEEKING_PATTERNS`）——说明用户在找方案但可能没找到：

```
^how to ...                       → 在问怎么做
^best ...                         → 在找最好的
... tool / tools$                 → 在找工具
^free ... / ... free$             → 在找免费方案
... online$                       → 在找在线方案
... generator / maker / converter → 在找特定类型工具
^what is ...                      → 在了解概念
... alternative                   → 在找替代品
```

判定规则：
- **has_brand = True**：至少检测到 **2 个**品牌信号（避免误判）
- **seeking = True**：至少检测到 **1 个**需求信号
- **too_early = True**：related_queries 完全为空（数据太少，建议观察）

品牌+需求可以同时存在（例如 "stealthgpt" 是品牌但用户也在搜 "best AI humanizer"）。

#### 2.3 Keyword Planner 批量查询（volume_check）

```python
mcp__seo-toolkit__keyword_planner(
    keywords=["kw1", "kw2", ..., "kw10"],  # 每批最多 10 个
    geo="us"
)
```

返回每个词的：
- `volume`：月均搜索量
- `competition_index`：竞争指数（0-100）
- `avg_cpc`：平均点击价格（美元）
- `competition`：竞争等级（LOW/MEDIUM/HIGH）

批量策略：每次最多 10 个词一批，减少 API 调用次数。

### build_profile 组装

当某个候选词的 age_result 和 chain_result 都到齐后（kp_result 可选），调用 `build_profile` 组装完整画像：

```python
profile = build_profile(
    candidate={"keyword": "xxx", "source_seed": "yyy", "rising_value": 5000, "is_breakout": True},
    age_result=age_data,       # 5y interest_over_time
    chain_result=chain_data,   # 7d related_queries
    kp_result=kp_data,         # keyword_planner 结果
)
```

输出 profile 包含所有评分所需字段：

```python
{
    "keyword": "xxx",
    "source_seed": "yyy",
    "rising_value": 5000,
    "is_breakout": True,
    "age_days": 45,          # 从 age_result 计算
    "first_seen": "2026-02",
    "trend": "rising",
    "growth_pattern": "sustained_rise",
    "has_brand": False,       # 从 chain_result 检测
    "seeking": True,
    "too_early": False,
    "brand_signals": [],
    "seeking_signals": ["'best xxx tool'"],
    "volume": 2400,           # 从 kp_result
    "competition_index": 8,
    "avg_cpc": 0.15,
    "competition": "LOW",
}
```

特殊处理：如果是 Breakout 词且无法从 5y 数据判断年龄（`age_days=None`），保守估计为 7 天，趋势设为 `breakout`。

### 状态持久化

```
~/.config/opportunity-finder/runs/{run_id}/
  ├── profile_raw.json       # {keyword: {age_result, chain_result, kp_result}}
  └── profile_progress.json  # {keyword: 完整 profile}
```

- 每收到一个 MCP 结果就追加到 `profile_raw.json`
- 当某个词的 age + chain 都到齐后，自动调用 `build_profile` 写入 `profile_progress.json`
- 中断重启时，已有 profile 的词会被跳过

---

## Stage 3: SCORE（评分）

### 目的

对所有完成画像的候选词计算 0-100 的机会分数，并应用淘汰规则。

### 执行方式

本阶段**无 MCP 调用**，纯本地计算：

```python
scored = [score_opportunity(profile) for profile in all_profiles]
ranked = rank_opportunities(scored)
```

评分算法详情（公式、淘汰规则、校准示例）见 `references/scoring-algorithm.md`。

输出 `scored.json`（已排序：合格词按分降序，淘汰词放末尾）。

---

## Stage 4: REPORT（报告生成）

### 目的

将评分结果渲染为可读的 Markdown 报告。

### 报告结构

```markdown
# Opportunity Finder 报告

> 运行时间: 2026-03-31 14:00
> 种子词: vibe coding, openclaw, ...
> 地区: us
> 候选词扫描: 42 | 合格: 28 | 淘汰: 14

## 评分说明
  (维度释义 + 等级对照表)

## 机会详情
  ### #1: keyword — Grade A (75/100)
  (机会卡片：证据表 + 判断 + 来源信息)
  ---
  ### #2: ...

## 对比矩阵
  (一行一词的表格，列出所有核心指标和子分)

## 已淘汰关键词
  (淘汰原因 + 关键数据)
```

### 机会卡片内容

每张卡片包含：

1. **标题行**：排名 + 关键词 + 等级 + 总分
2. **证据表**：月搜索量、趋势年龄、趋势方向、增长形态、竞争指数、平均 CPC、品牌信号，每行对应子分
3. **判断（verdict）**：一句话总结核心亮点（如"超新词(7天)；用户在找方案；无品牌占位"）
4. **信号详情**：品牌信号列表、需求信号列表（如有）
5. **来源信息**：来源种子词 + Rising 值

### 对比矩阵

横向对比所有合格机会的核心指标，便于快速筛选：

```
| # | 关键词 | 量 | 年龄 | 竞争 | CPC | D | V | M | F | 总分 | 等级 |
```

### 淘汰表

列出所有被淘汰的词及其原因，便于复查：

```
| 关键词 | 原因 | 关键数据 |
| chatgpt | 品牌+老词(>1年)：已有成熟产品 | vol=50000, age=800d |
```

### 状态持久化

```
~/.config/opportunity-finder/runs/{run_id}/
  └── report.md    # 最终报告文件
```

---

## 断点续跑与自动编排

### 状态目录

所有运行状态：`~/.config/opportunity-finder/runs/{run_id}/`（含 meta.json、各阶段进度文件、最终 report.md）。

### 恢复逻辑

`generate_stage_plan` 会检查已完成的进度并跳过：
- **SCAN**：跳过 `scan_progress.json` 中已有的种子
- **PROFILE**：跳过 `profile_progress.json` 中已有画像的候选词
- **SCORE/REPORT**：无状态，直接重跑

### Claude 编排循环

```python
run = create_run(seeds=[...])
while stage != "done":
    plan = generate_stage_plan(run_id)
    for step in plan:
        if step["tool"]:
            result = mcp__google-trends__query_trends(**step["params"])
        else:
            result = {}
        process_stage_result(run_id, step["candidate_key"], result)
    advance_stage(run_id)  # scan → profile → score → report → done
```

- `step["tool"]` 为 `None` 时表示本地计算（Stage 3/4）
- 每个 stage 全部 `stage_complete=True` 后才能推进
