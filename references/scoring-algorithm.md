# 评分算法详细文档

Opportunity Finder 使用 0-100 分制评估每个候选词的蓝海机会价值。
总分由 4 个子分加权组成，评分前先过硬性淘汰关卡。

---

## 总分结构

```
总分 = Demand(/30) + Vacancy(/40) + Monetization(/20) + Feasibility(/10)
```

**权重设计理念**：
- **Vacancy 占 40%**（最高权重）：核心问题是"有没有人做"，供给空缺是蓝海的定义
- **Demand 占 30%**：没有需求的空缺毫无意义
- **Monetization 占 20%**：能变现才值得投入
- **Feasibility 占 10%**：独立开发者视角，低竞争+时间窗口

---

## 硬性淘汰规则

评分之前先检查以下条件。触发任意一条则 `disqualified=True`，评分直接置零，等级标记为 `X`。

### 规则一：品牌 + 老词

```python
if has_brand and age_days > 365:
    return "品牌+老词(>1年)：已有成熟产品"
```

**逻辑**：如果一个词已经有明确的品牌占位（login/pricing/install 等信号），并且存在超过一年，说明市场已有成熟产品，不是蓝海。

**示例**：`chatgpt`（品牌信号充分 + 存在 800+ 天）、`canva`、`notion`

### 规则二：下降 + 低量

```python
if trend == "declining" and volume < 500:
    return "下降趋势+低搜索量(<500)：需求在消退"
```

**逻辑**：趋势在下降且绝对搜索量已经很低，需求正在消退，不值得进入。

**示例**：`clawdbot`（已衰退到个位数）

### 规则三：尖峰已过

```python
if growth_pattern == "spike" and age_days > 60:
    return "尖峰已过(>60天)：炒作已结束"
```

**逻辑**：增长形态是尖峰（当前值已跌到峰值的 30% 以下），且出现已超 60 天，说明是一波炒作/事件驱动，窗口已关闭。

**注意**：60 天内的 spike 不淘汰——可能还有机会。

### 规则四：数据太少

```python
if too_early:
    return "数据太少(related_queries为空)：太早期，建议观察"
```

**逻辑**：链式探索时 related_queries 完全为空，说明 Google Trends 还没有足够数据。太早期的词无法做出可靠判断，标记淘汰但建议后续观察。

---

## 子分一：Demand 需求强度（满分 30）

衡量"有多少人在搜索这个词"以及"需求是否在增长"。

### 公式

```
Demand = Volume分(0-15) + Trend分(0-8) + Pattern分(0-7)
```

### Volume 分（0-15）：搜索量

使用对数缩放，避免大词碾压小词：

```python
if volume <= 0:     vol_score = 0
elif volume >= 10000: vol_score = 15
else: vol_score = (log10(volume) / log10(10000)) * 15
```

| 月搜索量 | 得分 | 说明 |
|----------|------|------|
| 0 | 0 | 无搜索量 |
| 10 | 3.75 | 极小 |
| 100 | 7.5 | 小众 |
| 1,000 | 11.25 | 有量 |
| 5,000 | 13.9 | 较大 |
| 10,000+ | 15 | 满分 |

### Trend 分（0-8）：趋势方向

| 趋势 | 得分 | 含义 |
|------|------|------|
| `breakout` | 8 | Google Trends 标记为 Breakout（value >= 5000） |
| `rising` | 7 | 显著上升 |
| `stable` | 4 | 平稳 |
| `declining` | 0 | 下降 |
| 其他/未知 | 3 | 默认 |

### Pattern 分（0-7）：增长形态

| 形态 | 得分 | 含义 |
|------|------|------|
| `sustained_rise` | 7 | 持续上升，最健康 |
| `accelerating` | 7 | 加速增长，同样优秀 |
| `plateau` | 4 | 平台期，增长停滞 |
| `spike` | 2 | 尖峰型，可能是炒作 |
| `declining` | 0 | 已在下降 |
| 其他/未知 | 3 | 默认 |

---

## 子分二：Vacancy 供给空缺（满分 40）

衡量"现有市场上有没有产品在占这个词"。这是**权重最高的维度**。

### 公式

```
Vacancy = Age分(0-15) + Competition分(0-12) + CPC异常分(0-8) + Brand分(0-5)
         （上限 40，取 min）
```

### Age 分（0-15）：趋势年龄

词越新，越可能没有对应产品：

| 年龄（天） | 得分 | 说明 |
|------------|------|------|
| 无法判断 | 10 | 给中间分 |
| <= 30 | 15 | 超新词，满分 |
| 31-90 | 12 | 新词 |
| 91-180 | 8 | 半年内 |
| 181-365 | 4 | 一年内 |
| > 365 | 0 | 老词 |

### Competition 分（0-12）：竞争指数

Google Ads Keyword Planner 的竞争指数（0-100），越低说明广告主越少，市场越空：

| 竞争指数 | 得分 | 说明 |
|----------|------|------|
| 无数据 | 6 | 默认中间分 |
| < 10 | 12 | 几乎无竞争，满分 |
| 10-20 | 10 | 低竞争 |
| 21-40 | 6 | 中等 |
| 41-60 | 2 | 较高 |
| > 60 | 0 | 竞争激烈 |

### CPC 异常分（0-8）：搜索量高但 CPC 低

高搜索量 + 低 CPC = 有人搜但没人花钱买广告 = 未被商业化的机会：

| 条件 | 得分 | 说明 |
|------|------|------|
| volume >= 1000 且 CPC < $0.20 | 8 | 明显未被货币化 |
| volume >= 1000 且 CPC < $0.50 | 5 | 较低货币化 |
| volume >= 500 且 CPC < $0.30 | 4 | 中等信号 |
| CPC < $0.10（任意量） | 3 | CPC 极低 |
| 其他 | 0 | 无异常 |

### Brand 分（0-5）：品牌缺失

| 条件 | 得分 | 说明 |
|------|------|------|
| 无品牌信号（`has_brand=False`） | 3 | 无品牌占位 |
| 有需求信号（`seeking=True`） | +2 | 用户在找方案 |
| 有品牌信号 | 0 | 已被占位 |

两个条件可叠加：无品牌 + 有 seeking = 5 分（满分）。

---

## 子分三：Monetization 变现潜力（满分 20）

衡量"如果做了这个产品，能不能赚钱"。

### 公式

```
Monetization = CPC水平分(0-10) + Revenue代理分(0-10)
```

### CPC 水平分（0-10）

CPC 反映广告主愿意为这个词付多少钱，间接反映商业价值：

| CPC（美元） | 得分 | 说明 |
|-------------|------|------|
| 无数据 | 3 | 默认分 |
| < $0.10 | 0 | 无商业价值 |
| $0.10-0.49 | 3 | 低 |
| $0.50-1.00 | 5 | 中等 |
| $1.01-3.00 | 7 | 较高 |
| $3.01-5.00 | 9 | 高 |
| > $5.00 | 10 | 极高 |

### Revenue 代理分（0-10）

用 `volume * avg_cpc` 作为营收潜力的代理指标：

| Revenue 代理值 | 得分 | 说明 |
|----------------|------|------|
| 无数据 | 2 | 默认分 |
| < $50 | 0 | 太小 |
| $50-499 | 4 | 小规模 |
| $500-1,999 | 7 | 中等 |
| >= $2,000 | 10 | 可观 |

**注意**：Vacancy 中 CPC 低是加分（未被货币化），而 Monetization 中 CPC 高是加分（变现潜力大）。两者不矛盾——最理想的情况是"搜索量大 + CPC 中等"，既有空缺又能变现。

---

## 子分四：Feasibility 可行性（满分 10）

衡量"作为独立开发者，能不能做成"。

### 公式

```
Feasibility = Competition分(0-6) + TimeWindow分(0-4)
```

### Competition 分（0-6）

| 竞争指数 | 得分 | 说明 |
|----------|------|------|
| 无数据 | 3 | 默认分 |
| < 20 | 6 | 低竞争，容易进入 |
| 20-39 | 4 | 中低 |
| 40-59 | 2 | 中高 |
| >= 60 | 0 | 高竞争，难以突破 |

### Time Window 分（0-4）

| 年龄（天） | 得分 | 说明 |
|------------|------|------|
| 无数据 | 2 | 默认分 |
| <= 90 | 4 | 窗口期内，时间充裕 |
| 91-180 | 2 | 窗口期尾端 |
| > 180 | 0 | 窗口已过 |

---

## 等级映射

| 等级 | 分数范围 | 含义 | 建议行动 |
|------|----------|------|----------|
| **S** | 80+ | 极佳机会 | 立即行动，最高优先级 |
| **A** | 65-79 | 强机会 | 值得深入调研和原型开发 |
| **B** | 50-64 | 值得观察 | 收集更多数据，关注趋势变化 |
| **C** | 35-49 | 边缘机会 | 风险较高，除非有独特优势否则跳过 |
| **D** | <35 | 跳过 | 不推荐投入 |
| **X** | 淘汰 | 硬性淘汰 | 触发淘汰规则，不参与评分 |

---

## 校准示例

以下是三个典型案例的期望评分，用于验证算法是否合理校准。

### 示例 1：clarity bubble — 期望 ~75 (A)

```python
profile = {
    "keyword": "clarity bubble",
    "age_days": 45,
    "trend": "rising",
    "growth_pattern": "sustained_rise",
    "volume": 2400,
    "competition_index": 8,
    "avg_cpc": 0.15,
    "has_brand": True,      # 已有品牌（clarity bubble 是产品名）
    "seeking": False,
    "too_early": False,
}
```

**淘汰检查**：`has_brand=True` 但 `age_days=45` (<365)，不触发淘汰。通过。

**子分计算**：

| 维度 | 计算过程 | 得分 |
|------|----------|------|
| Demand | vol=2400→log缩放≈12.6 + rising→7 + sustained_rise→7 | **≈26.6/30** |
| Vacancy | age=45→12 + comp=8→12 + (vol=2400,cpc=0.15→CPC异常≈5) + brand=True→0 | **≈29/40** |
| Monetization | cpc=0.15→3 + rev=2400*0.15=360→4 | **7/20** |
| Feasibility | comp=8→6 + age=45→4 | **10/10** |

**总分**：≈72.6，等级 **A**。

**解读**：clarity bubble 是新兴 AI humanizer 品牌，虽然已有产品但非常年轻（45天），竞争极低，搜索量不错，增长持续。作为已有品牌，Monetization 较低（CPC 低说明还没有广告主争抢），但 Vacancy 高是因为年龄新+竞争低。适合做 SEO 页面或替代品。

### 示例 2：chatgpt — 期望被淘汰 (X)

```python
profile = {
    "keyword": "chatgpt",
    "age_days": 800,
    "trend": "stable",
    "growth_pattern": "plateau",
    "volume": 50000,
    "competition_index": 90,
    "avg_cpc": 2.50,
    "has_brand": True,
    "seeking": False,
    "too_early": False,
}
```

**淘汰检查**：`has_brand=True` 且 `age_days=800` (>365) → **触发规则一**。

**结果**：`disqualified=True`，原因"品牌+老词(>1年)：已有成熟产品"，分数 0，等级 X。

**解读**：chatgpt 是典型的成熟品牌词——有登录、有定价、有评价、存在超过两年、竞争指数高达 90。完全不是蓝海，直接淘汰。

### 示例 3：vibe coding xr — 期望 ~65 (A/B 边界)

```python
profile = {
    "keyword": "vibe coding xr",
    "age_days": 7,
    "trend": "breakout",
    "growth_pattern": "spike",     # 注意：虽然是 breakout 但可能是 spike 形态
    "volume": 100,
    "competition_index": 0,
    "avg_cpc": None,               # 无 CPC 数据
    "has_brand": False,
    "seeking": True,
    "too_early": False,
}
```

**淘汰检查**：
- `has_brand=False`，不触发规则一
- `trend=breakout`，不是 declining，不触发规则二
- `growth_pattern=spike` 但 `age_days=7` (<60)，不触发规则三
- `too_early=False`，不触发规则四

**通过淘汰检查。**

**子分计算**：

| 维度 | 计算过程 | 得分 |
|------|----------|------|
| Demand | vol=100→7.5 + breakout→8 + spike→2 | **17.5/30** |
| Vacancy | age=7→15 + comp=0→12 + (cpc=None→0异常) + brand=False→3+seeking→2=5 | **32/40** |
| Monetization | cpc=None→3 + rev=None→2 | **5/20** |
| Feasibility | comp=0→6 + age=7→4 | **10/10** |

**总分**：≈64.5，等级 **B**（接近 A 的 65 分线）。

**解读**：vibe coding xr 是一个超新的 Breakout 词（7天），完全无竞争、无品牌、有 seeking 信号——Vacancy 极高。但搜索量很小（100）、无 CPC 数据——Demand 和 Monetization 较弱。典型的"有空缺但规模未定"的早期机会，值得观察但暂不必重仓。

---

## 权重调优指南

修改 `scoring.py` 中的参数。常见调优方向：

| 现象 | 调整建议 |
|------|----------|
| 有量但有产品的词被高估 | 提高 Vacancy 权重（如 40→45） |
| 太多低量词被选入 | 提高 Demand/Volume 分占比 |
| CPC 极低的词评分偏高 | 降低 Vacancy/CPC异常分权重 |
| 市场节奏更快 | 收紧年龄分段（如 90→60 天为"新"） |
| 等级筛选不够严格 | 上调等级线（如 A 从 65 调到 70） |

---

## 常见评分模式解读

| 模式 | 特征 | 典型得分 | 建议 |
|------|------|----------|------|
| 超新+无品牌+有量 | age<30, !brand, vol>1000 | 75-90 (S/A) | 最佳机会，立即行动 |
| 超新+无品牌+无量 | age<30, !brand, vol<100 | 55-70 (B/A) | 有潜力但需等量起来 |
| 新品牌+年轻 | age<180, brand, seeking | 50-70 (B/A) | 做替代品或 SEO 页 |
| 老品牌 | age>365, brand | 淘汰 (X) | 跳过 |
| 高量+高竞争 | vol>10000, comp>60 | 30-50 (D/C) | 红海，不适合独立开发者 |
| spike 早期 | spike, age<60 | 50-65 (B) | 有窗口但要快 |
| spike 晚期 | spike, age>60 | 淘汰 (X) | 已过窗口 |

---

## 算法局限性

1. **依赖 Google Trends 数据质量**：部分极小众词可能没有 Trends 数据，导致 age_days 和 growth_pattern 为 unknown
2. **Keyword Planner 批量延迟**：有时 kp_result 在 age/chain 之后才到达，此时 build_profile 中 volume/cpc/competition 为默认值 0/None
3. **品牌检测有误差**：某些通用词可能意外匹配品牌信号（如 "app" 后缀），因此要求至少 2 个品牌信号才确认
4. **单一市场视角**：当前仅支持单个 geo 参数，跨市场机会需要多次运行对比
