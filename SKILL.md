---
name: opportunity-finder
description: >
  自动发现"有需求无产品"的蓝海机会：从种子词扫描 Google Trends Breakout/Rising 词，
  通过链式探索判断品牌 vs 需求空白，结合搜索量和竞争数据评分排名。
  Use when users ask to (1) find untapped product opportunities, (2) discover keywords
  with demand but no product, (3) run an automated opportunity scan, (4) analyze market gaps.
  Trigger phrases include "find opportunities", "opportunity scan", "market gap",
  "发现机会", "蓝海", "需求无产品", "机会扫描", "跑一轮发现".
---

# Opportunity Finder — 蓝海机会自动发现

基于 Google Trends + Keyword Planner 数据，自动发现有搜索需求但无对应产品的机会。
挖掘全自动，人只负责审核报告。

## 前提条件

- `mcp__google-trends__query_trends` MCP 工具可用（Chrome 扩展已连接，端口 7789）
- `mcp__google-trends__keyword_planner` MCP 工具可用（如需搜索量数据）
- 种子词来源：seo-toolkit 的 root_words（`~/.config/seo-toolkit/root_words.json`）或手动指定

## 快速开始

### 1. 创建运行

```bash
# 使用 root_words 活跃词作为种子
python scripts/pipeline.py create --geo us --name weekly

# 或手动指定种子
python scripts/pipeline.py create --seeds "vibe coding,AI agent,openclaw" --geo us
```

### 2. 执行流水线（Claude 自动编排）

```python
# Claude 按此模式自动执行：
run = create_run(seeds=[...])

while stage != "done":
    plan = generate_stage_plan(run_id)
    for step in plan:
        if step["tool"]:
            result = mcp_call(step["tool"], step["params"])  # Claude 调用 MCP
        else:
            result = {}
        process_stage_result(run_id, step["candidate_key"], result)
    advance_stage(run_id)
```

### 3. 查看报告

```bash
python scripts/pipeline.py report <run_id>
```

## 流水线 5 阶段

```
[SCAN] → [PROFILE] → [SCORE] → [VERIFY] → [REPORT]
  7d相关词   5y年龄      粗评0-100    SEMrush      Markdown
  rising     品牌检测    等级SABCD    KDROI验证    报告
  breakout   搜索量est   淘汰规则     真实volume/KD/CPC
```

### VERIFY 阶段（SEMrush KDROI 验证）

对 Score 阶段的 Top 10 合格词，用 SEMrush 获取真实数据。
复用 seo-toolkit 的 `kdroi_batch_js()` 生成 JS 代码。

```python
# generate_stage_plan() 返回 JS 代码和执行指引
plan = generate_stage_plan(run_id)
# plan[0] 包含 js_code, keywords, instructions

# Claude 执行（复用 seo-toolkit 的 SEMrush 认证流程）：
# 1. browser_navigate("https://dash.3ue.co/") → 登录
# 2. 点击 SEMrush 卡片「打开」→ 跳转 sem.3ue.co
# 3. browser_run_code: async (page) => { return await page.evaluate(js_code); }
# 4. process_stage_result(run_id, "verify_batch", semrush_result)
```

注意：SEMrush 通过 dash.3ue.co 代理平台访问，不是 semrush.com 直接访问。
认证凭据存储在 `~/.config/seo-toolkit/credentials.json`。

## 按需加载详细文档

| 任务 | 参考文件 |
|------|----------|
| 流水线各阶段详细逻辑、数据流 | `references/pipeline-stages.md` |
| 评分算法公式、权重、校准 | `references/scoring-algorithm.md` |

## 函数速查表

### discovery.py — 扫描 + 画像

| 函数 | 用途 |
|------|------|
| `get_active_seeds()` | 从 root_words 获取活跃种子词 |
| `plan_scan(seeds, geo)` | 生成 Stage 1 MCP 调用计划 |
| `process_scan_result(seed, data)` | 处理 related_queries 结果，提取候选词 |
| `deduplicate_candidates(all, max)` | 去重取 top N |
| `plan_profile(candidates, geo)` | 生成 Stage 2 MCP 调用计划 |
| `detect_brand_signals(kw, data)` | 品牌 vs 需求检测 |
| `classify_growth_pattern(data, kw)` | 增长形态分类 |
| `build_profile(candidate, age, chain, kp)` | 组装完整画像 |

### scoring.py — 评分

| 函数 | 用途 |
|------|------|
| `score_opportunity(profile)` | 计算 0-100 机会评分 |
| `rank_opportunities(scored)` | 排序（合格优先，按分降序）|
| `compute_demand_score(vol, trend, pattern)` | 需求分 /30 |
| `compute_vacancy_score(age, comp, cpc, vol, brand, seeking)` | 空缺分 /40 |
| `compute_monetization_score(cpc, vol)` | 变现分 /20 |
| `compute_feasibility_score(comp, age)` | 可行性分 /10 |
| `check_disqualified(profile)` | 硬性淘汰检查 |

### pipeline.py — 编排

| 函数 | 用途 |
|------|------|
| `create_run(seeds, geo, name)` | 创建新运行 |
| `generate_stage_plan(run_id)` | 生成当前阶段 MCP 调用列表 |
| `process_stage_result(run_id, key, result)` | 处理结果 + 更新状态 |
| `advance_stage(run_id)` | 推进到下一阶段 |
| `get_run(run_id)` | 查看运行状态 |
| `list_runs()` | 列出所有运行 |
| `get_report(run_id)` | 获取报告 |

### report.py — 报告

| 函数 | 用途 |
|------|------|
| `generate_report(scored, meta)` | 生成完整 Markdown 报告 |

## 关键种子策略

**不要用大品类词**（如 "AI tool", "free app"）→ 只出老面孔。
**要用 root_words 中的新兴词**（如 "vibe coding", "AI agent"）→ 产出真正新的 rising 信号。

## MCP 工具调用

```python
# Stage 1: 扫描
query_trends(keywords=["vibe coding"], timeframe="7d", geo="us", data_type="related_queries")

# Stage 2: 年龄检测
query_trends(keywords=["keyword"], timeframe="5y", geo="us", data_type="interest_over_time")

# Stage 2: 链式探索（品牌检测）
query_trends(keywords=["keyword"], timeframe="7d", geo="us", data_type="related_queries")

# Stage 2: 搜索量（批量）
keyword_planner(keywords=["kw1", "kw2", ...], geo="us")
```

## 数据存储

```
~/.config/opportunity-finder/runs/
  └── {run_id}/
      ├── meta.json              # 运行元数据
      ├── scan_progress.json     # Stage 1 进度
      ├── all_scan_candidates.json
      ├── candidates.json        # 去重后的候选词
      ├── profile_progress.json  # Stage 2 画像结果
      ├── profile_raw.json       # Stage 2 原始数据
      ├── scored.json            # Stage 3 评分结果
      └── report.md              # Stage 4 最终报告
```

## 评分速览

| 维度 | 满分 | 核心信号 |
|------|------|----------|
| Demand | 30 | 搜索量 + 趋势方向 + 增长形态 |
| Vacancy | 40 | 年龄 + 竞争指数 + CPC异常 + 品牌缺失 |
| Monetization | 20 | CPC水平 + 营收代理 |
| Feasibility | 10 | 竞争度 + 时间窗口 |

等级：**S**(80+) / **A**(65-79) / **B**(50-64) / **C**(35-49) / **D**(<35)
