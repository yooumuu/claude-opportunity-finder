"""
Discovery Engine - Stage 1 (SCAN) + Stage 2 (PROFILE) 逻辑

负责：
  - 从种子词扫描 rising/breakout 候选词
  - 链式探索判断品牌 vs 需求
  - 趋势年龄分析
  - 增长形态分类
"""

import json
import re
import sys
from pathlib import Path

# 复用 seo-toolkit 的函数
SEO_TOOLKIT_PATH = Path.home() / ".claude" / "skills" / "seo-toolkit"
if SEO_TOOLKIT_PATH.exists():
    sys.path.insert(0, str(SEO_TOOLKIT_PATH))

try:
    from scripts.new_keywords import extract_rising_keywords, analyze_newness, is_breakout
except ImportError:
    # Fallback: 内联实现核心函数
    BREAKOUT_VALUE = 5000

    def is_breakout(item: dict) -> bool:
        return item.get("value", 0) >= BREAKOUT_VALUE

    def extract_rising_keywords(related_queries_data: dict, min_value: int = 0) -> list[dict]:
        results = []
        if not related_queries_data or "data" not in related_queries_data:
            return results
        data = related_queries_data["data"]
        for keyword, queries in data.items():
            rising = queries.get("rising", [])
            for item in rising:
                if item.get("value", 0) >= min_value:
                    results.append({
                        "keyword": item.get("query", ""),
                        "value": item.get("value", 0),
                        "source": keyword,
                        "is_breakout": is_breakout(item),
                    })
        results.sort(key=lambda x: x["value"], reverse=True)
        return results

    def analyze_newness(keyword: str, trends_data: dict) -> dict:
        result = {"keyword": keyword, "is_new": False, "first_seen": None, "age_days": None, "trend": "unknown"}
        if not trends_data or "data" not in trends_data:
            return result
        data = trends_data["data"]
        if isinstance(data, list):
            points = data
        elif isinstance(data, dict):
            points = list(data.values())[0] if data else []
        else:
            return result
        # 找第一个非零数据点
        for point in points:
            val = None
            if isinstance(point, dict):
                val = point.get(keyword) or point.get("value")
                date_str = point.get("date", point.get("formattedTime", ""))
            if val and val > 0:
                result["first_seen"] = date_str
                break
        return result


try:
    from scripts.root_words import load_root_words
except ImportError:
    def load_root_words() -> list[dict]:
        config_path = Path.home() / ".config" / "seo-toolkit" / "root_words.json"
        if config_path.exists():
            return json.loads(config_path.read_text())
        # 也检查项目目录
        alt_path = SEO_TOOLKIT_PATH / "data" / "root_words.json"
        if alt_path.exists():
            return json.loads(alt_path.read_text())
        return []


# ============================================================
# Stage 1: SCAN - 种子扫描
# ============================================================

def get_active_seeds() -> list[dict]:
    """从 root_words 获取活跃种子词。"""
    words = load_root_words()
    return [w for w in words if w.get("status") == "active"]


def plan_scan(seeds: list[str] = None, geo: str = "us", timeframe: str = "7d") -> list[dict]:
    """
    生成 Stage 1 的 MCP 调用计划。

    如果不传 seeds，自动从 root_words 加载活跃种子词。
    返回 [{action, tool, params, candidate_key}, ...]
    """
    if seeds is None:
        active = get_active_seeds()
        seeds = [w["word"] for w in active]

    plan = []
    for seed in seeds:
        plan.append({
            "action": f"扫描 '{seed}' 的上升词",
            "tool": "query_trends",
            "params": {
                "keywords": [seed],
                "timeframe": timeframe,
                "geo": geo,
                "data_type": "related_queries",
            },
            "candidate_key": f"scan_{seed}",
        })
    return plan


def process_scan_result(seed: str, related_queries_data: dict) -> list[dict]:
    """
    处理 query_trends related_queries 结果，提取候选词。

    返回 [{keyword, source_seed, rising_value, is_breakout}, ...]
    """
    rising = extract_rising_keywords(related_queries_data, min_value=0)
    candidates = []
    for item in rising:
        candidates.append({
            "keyword": item["keyword"],
            "source_seed": seed,
            "rising_value": item["value"],
            "is_breakout": item["is_breakout"],
        })

    # 从 top queries 中提取 seeking 信号词（优先级 × 100，让它们排在品牌词前面）
    SEEKING_KEYWORDS = ["how to", "best ", " tool", " tools", " app", "free ", "alternative", " maker", " generator", " converter", " online"]
    # 已知品牌名：如果 seeking 词包含这些，是品牌使用问题，不是产品机会
    KNOWN_BRANDS = [
        "openclaw", "opencode", "claude", "chatgpt", "gemini", "cursor", "replit",
        "lovable", "grammarly", "stealthgpt", "paperclip", "hermes", "perplexity",
        "copilot", "github", "google", "amazon", "apple", "microsoft",
        "deepseek", "ollama", "openai", "anthropic", "codex", "grok",
    ]
    if "data" in related_queries_data:
        data = related_queries_data["data"]
        for kw, queries in data.items():
            top = queries.get("top", [])
            for item in top:
                query = item.get("query", "")
                raw_value = item.get("value", 0)
                query_lower = query.lower()
                if any(p in query_lower for p in SEEKING_KEYWORDS):
                    # 过滤：如果包含已知品牌名 → 品牌使用问题，跳过
                    contains_brand = any(b in query_lower for b in KNOWN_BRANDS)
                    if contains_brand:
                        continue
                    if not any(c["keyword"] == query for c in candidates):
                        candidates.append({
                            "keyword": query,
                            "source_seed": seed,
                            "rising_value": raw_value * 100,  # × 100 提权排序
                            "is_breakout": False,
                            "is_seeking": True,
                            "raw_top_value": raw_value,  # 保留原始值作为 volume proxy
                        })

    return candidates


def deduplicate_candidates(all_candidates: list[dict], max_count: int = 50) -> list[dict]:
    """去重并取 top N。排序优先级：seeking词 > Breakout > rising_value。"""
    seen = {}
    for c in all_candidates:
        kw = c["keyword"].lower().strip()
        if kw not in seen or c["rising_value"] > seen[kw]["rising_value"]:
            seen[kw] = c
    deduped = list(seen.values())
    # seeking 词优先 > Breakout > value
    deduped.sort(key=lambda x: (x.get("is_seeking", False), x["is_breakout"], x["rising_value"]), reverse=True)
    return deduped[:max_count]


# ============================================================
# Stage 2: PROFILE - 画像
# ============================================================

def plan_profile(candidates: list[dict], geo: str = "us") -> list[dict]:
    """
    生成 Stage 2 的 MCP 调用计划。每个候选词需要：
      1. query_trends 5y → 年龄分析
      2. query_trends 7d related_queries → 链式探索/品牌检测
      3. keyword_planner (批量) → 搜索量/竞争/CPC
    """
    plan = []

    for c in candidates:
        kw = c["keyword"]

        # 5y 年龄检测
        plan.append({
            "action": f"检测 '{kw}' 年龄 (5y趋势)",
            "tool": "query_trends",
            "params": {
                "keywords": [kw],
                "timeframe": "5y",
                "geo": geo,
                "data_type": "interest_over_time",
            },
            "candidate_key": f"age_{kw}",
            "call_type": "age_check",
        })

        # 链式探索 - 品牌/需求检测
        plan.append({
            "action": f"链式探索 '{kw}' (品牌检测)",
            "tool": "query_trends",
            "params": {
                "keywords": [kw],
                "timeframe": "7d",
                "geo": geo,
                "data_type": "related_queries",
            },
            "candidate_key": f"chain_{kw}",
            "call_type": "chain_explore",
        })

    # keyword_planner 批量（每次最多 10 个）
    keywords = [c["keyword"] for c in candidates]
    for i in range(0, len(keywords), 10):
        batch = keywords[i:i + 10]
        plan.append({
            "action": f"查询搜索量/竞争 (batch {i // 10 + 1})",
            "tool": "keyword_planner",
            "params": {
                "keywords": batch,
                "geo": geo,
            },
            "candidate_key": f"volume_batch_{i // 10}",
            "call_type": "volume_check",
        })

    return plan


# ============================================================
# 品牌检测
# ============================================================

# 品牌信号模式：如果 related queries 中出现这些后缀，说明是已有产品
BRAND_SUFFIXES = [
    "login", "sign in", "signup", "sign up",
    "pricing", "price", "cost",
    "download", "install",
    "app", "extension",
    "review", "reviews",
    "coupon", "discount", "promo",
    "alternative", "alternatives",
    "vs ",
    "not working", "down",
    "cancel", "refund",
]

# 需求寻找信号：说明用户在找方案
SEEKING_PATTERNS = [
    r"^how to ",
    r"^best ",
    r" tool$",
    r" tools$",
    r"^free ",
    r" free$",
    r" online$",
    r" generator$",
    r" maker$",
    r" converter$",
    r" calculator$",
    r"^what is ",
    r" alternative",
]


def detect_brand_signals(keyword: str, related_queries_data: dict) -> dict:
    """
    分析 related queries 判断是品牌还是需求。

    返回:
      has_brand: bool - 是否有品牌信号
      seeking: bool - 是否有需求寻找信号
      too_early: bool - 数据太少无法判断
      brand_signals: list[str] - 检测到的品牌信号
      seeking_signals: list[str] - 检测到的需求信号
    """
    result = {
        "has_brand": False,
        "seeking": False,
        "too_early": False,
        "brand_signals": [],
        "seeking_signals": [],
    }

    if not related_queries_data or "data" not in related_queries_data:
        result["too_early"] = True
        return result

    data = related_queries_data["data"]
    all_queries = []

    for kw, queries in data.items():
        for item in queries.get("top", []):
            all_queries.append(item.get("query", "").lower())
        for item in queries.get("rising", []):
            all_queries.append(item.get("query", "").lower())

    if not all_queries:
        result["too_early"] = True
        return result

    kw_lower = keyword.lower()

    # 检测品牌信号
    for query in all_queries:
        for suffix in BRAND_SUFFIXES:
            if suffix in query and kw_lower in query:
                signal = f"'{query}' (含 '{suffix}')"
                if signal not in result["brand_signals"]:
                    result["brand_signals"].append(signal)

    # 检测需求寻找信号
    for query in all_queries:
        for pattern in SEEKING_PATTERNS:
            if re.search(pattern, query):
                signal = f"'{query}'"
                if signal not in result["seeking_signals"]:
                    result["seeking_signals"].append(signal)

    result["has_brand"] = len(result["brand_signals"]) >= 2  # 至少 2 个品牌信号才确认
    result["seeking"] = len(result["seeking_signals"]) >= 1

    return result


# ============================================================
# 增长形态分类
# ============================================================

def classify_growth_pattern(time_series_data: dict, keyword: str) -> str:
    """
    分析趋势数据判断增长形态。

    返回: 'sustained_rise' | 'accelerating' | 'spike' | 'plateau' | 'declining' | 'unknown'
    """
    if not time_series_data or "data" not in time_series_data:
        return "unknown"

    data = time_series_data["data"]

    # 提取数值序列
    values = []
    if isinstance(data, list):
        for point in data:
            if isinstance(point, dict):
                val = point.get(keyword) or point.get("value", 0)
                try:
                    values.append(float(val) if val else 0)
                except (ValueError, TypeError):
                    values.append(0)
    elif isinstance(data, dict):
        # 可能是 {keyword: [{date, value},...]}
        series = data.get(keyword, [])
        if isinstance(series, list):
            for point in series:
                if isinstance(point, dict):
                    val = point.get("value", point.get(keyword, 0))
                    try:
                        values.append(float(val) if val else 0)
                    except (ValueError, TypeError):
                        values.append(0)

    if len(values) < 4:
        return "unknown"

    # 取最近的数据分析
    n = len(values)
    recent = values[max(0, n - 4):]  # 最近 4 个点
    earlier = values[max(0, n - 12):max(0, n - 4)]  # 之前 8 个点

    if not earlier:
        earlier = values[:max(1, n // 2)]

    avg_recent = sum(recent) / len(recent) if recent else 0
    avg_earlier = sum(earlier) / len(earlier) if earlier else 0
    peak = max(values)

    if avg_earlier == 0:
        if avg_recent > 0:
            return "sustained_rise"
        return "unknown"

    ratio = avg_recent / avg_earlier

    # 判断逻辑
    if peak > 0 and avg_recent < peak * 0.3:
        return "spike"  # 峰值后大幅下降
    elif ratio > 1.5:
        return "accelerating"
    elif ratio > 1.1:
        return "sustained_rise"
    elif ratio > 0.85:
        return "plateau"
    else:
        return "declining"


# ============================================================
# Profile 组装
# ============================================================

def build_profile(
    candidate: dict,
    age_result: dict = None,
    chain_result: dict = None,
    kp_result: dict = None,
) -> dict:
    """
    将各阶段数据组装成完整 profile。

    candidate: {keyword, source_seed, rising_value, is_breakout}
    age_result: query_trends 5y interest_over_time 结果
    chain_result: query_trends 7d related_queries 结果
    kp_result: keyword_planner 单个关键词结果 {volume, competition_index, avg_cpc, ...}
    """
    kw = candidate["keyword"]
    profile = {
        "keyword": kw,
        "source_seed": candidate.get("source_seed", ""),
        "rising_value": candidate.get("rising_value", 0),
        "is_breakout": candidate.get("is_breakout", False),
    }

    # 年龄分析
    if age_result:
        newness = analyze_newness(kw, age_result)
        profile["age_days"] = newness.get("age_days")
        profile["first_seen"] = newness.get("first_seen")
        profile["trend"] = newness.get("trend", "unknown")
        profile["growth_pattern"] = classify_growth_pattern(age_result, kw)
    else:
        profile["age_days"] = None
        profile["first_seen"] = None
        profile["trend"] = "unknown"
        profile["growth_pattern"] = "unknown"

    # 如果是 breakout 且无年龄数据，推断为超新
    if profile["is_breakout"] and profile["age_days"] is None:
        profile["age_days"] = 7  # 保守估计 7 天
        profile["trend"] = "breakout"

    # 品牌检测
    if chain_result:
        brand_info = detect_brand_signals(kw, chain_result)
        profile["has_brand"] = brand_info["has_brand"]
        profile["seeking"] = brand_info["seeking"]
        profile["too_early"] = brand_info["too_early"]
        profile["brand_signals"] = brand_info["brand_signals"]
        profile["seeking_signals"] = brand_info["seeking_signals"]
    else:
        profile["has_brand"] = False
        profile["seeking"] = False
        profile["too_early"] = candidate.get("is_seeking", False) is False  # seeking 词不算 too_early
        profile["brand_signals"] = []
        profile["seeking_signals"] = []

    # 关键词自身的 seeking 自检：如果关键词本身就是 seeking 模式，直接标记
    kw_lower = kw.lower()
    keyword_is_seeking = any(re.search(p, kw_lower) for p in SEEKING_PATTERNS)
    if keyword_is_seeking or candidate.get("is_seeking", False):
        profile["seeking"] = True
        profile["too_early"] = False  # seeking 词有明确信号，不算太早期
        if keyword_is_seeking:
            profile["seeking_signals"].append(f"关键词自身匹配 seeking 模式")

    # 搜索量/竞争
    if kp_result:
        profile["volume"] = kp_result.get("volume", 0)
        profile["competition_index"] = kp_result.get("competition_index")
        profile["avg_cpc"] = kp_result.get("avg_cpc")
        profile["competition"] = kp_result.get("competition", "")
    else:
        # 用 raw_top_value 估算搜索量（Google Trends value 0-100 → 粗略映射）
        # value=100 的 top query 通常对应月搜量 1000-10000+
        # value=10 通常对应 100-500
        raw_val = candidate.get("raw_top_value", 0)
        if raw_val > 0:
            profile["volume"] = int(raw_val * 100)  # 粗略估算：value × 100
            profile["volume_source"] = "trends_proxy"
        else:
            profile["volume"] = 0
            profile["volume_source"] = "none"
        profile["competition_index"] = None
        profile["avg_cpc"] = None
        profile["competition"] = ""

    return profile


# ============================================================
# CLI
# ============================================================

def main():
    if len(sys.argv) < 2:
        print("Usage:")
        print("  python discovery.py seeds                     # 显示活跃种子词")
        print("  python discovery.py plan-scan [geo]           # 生成扫描计划")
        print("  python discovery.py process-scan '<json>'     # 处理扫描结果")
        print("  python discovery.py detect-brand '<kw>' '<json>'  # 品牌检测")
        return

    cmd = sys.argv[1]

    if cmd == "seeds":
        seeds = get_active_seeds()
        for s in seeds:
            print(f"  {s['word']:30s} (last: {s.get('last_queried', 'never')}, notes: {s.get('notes', '')})")
        print(f"\n共 {len(seeds)} 个活跃种子词")

    elif cmd == "plan-scan":
        geo = sys.argv[2] if len(sys.argv) > 2 else "us"
        plan = plan_scan(geo=geo)
        print(json.dumps(plan, ensure_ascii=False, indent=2))

    elif cmd == "process-scan":
        data = json.loads(sys.argv[2])
        seed = sys.argv[3] if len(sys.argv) > 3 else "unknown"
        candidates = process_scan_result(seed, data)
        print(json.dumps(candidates, ensure_ascii=False, indent=2))

    elif cmd == "detect-brand":
        kw = sys.argv[2]
        data = json.loads(sys.argv[3])
        result = detect_brand_signals(kw, data)
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
