"""
Opportunity Scoring Engine

评分算法 (0-100):
  - Demand 需求强度 (30): volume + trend方向 + growth形态
  - Vacancy 供给空缺 (40): 趋势年龄 + competition_index + CPC异常 + 无品牌
  - Monetization 变现 (20): CPC水平 + 营收代理
  - Feasibility 可行性 (10): 竞争度 + 时间窗口
"""

import json
import math
import sys
from typing import Optional


# ============================================================
# 硬性淘汰规则
# ============================================================

def check_disqualified(profile: dict) -> tuple[bool, str]:
    """检查是否触发硬性淘汰条件。返回 (是否淘汰, 原因)。"""
    has_brand = profile.get("has_brand", False)
    age_days = profile.get("age_days")
    trend = profile.get("trend", "")
    volume = profile.get("volume", 0)
    growth_pattern = profile.get("growth_pattern", "")
    too_early = profile.get("too_early", False)

    if has_brand and age_days is not None and age_days > 365:
        return True, "品牌+老词(>1年)：已有成熟产品"

    if trend == "declining" and volume < 500:
        return True, "下降趋势+低搜索量(<500)：需求在消退"

    if growth_pattern == "spike" and age_days is not None and age_days > 60:
        return True, "尖峰已过(>60天)：炒作已结束"

    if too_early:
        return True, "数据太少(related_queries为空)：太早期，建议观察"

    return False, ""


# ============================================================
# 子评分函数
# ============================================================

def compute_demand_score(volume: int, trend: str, growth_pattern: str) -> float:
    """需求强度评分 (0-30)。"""
    # Volume: 0-15
    if volume <= 0:
        vol_score = 0
    elif volume >= 10000:
        vol_score = 15
    else:
        vol_score = min(15, (math.log10(volume) / math.log10(10000)) * 15)

    # Trend direction: 0-8
    trend_map = {"breakout": 8, "rising": 7, "stable": 4, "declining": 0}
    trend_score = trend_map.get(trend, 3)

    # Growth pattern: 0-7
    pattern_map = {"sustained_rise": 7, "accelerating": 7, "plateau": 4, "spike": 2, "declining": 0}
    pattern_score = pattern_map.get(growth_pattern, 3)

    return round(vol_score + trend_score + pattern_score, 1)


def compute_vacancy_score(
    age_days: Optional[int],
    competition_index: Optional[int],
    avg_cpc: Optional[float],
    volume: int,
    has_brand: bool,
    seeking: bool,
) -> float:
    """供给空缺评分 (0-40)。核心评分维度。"""
    # Age: 0-15
    if age_days is None:
        age_score = 10  # 无法判断年龄，给中间分
    elif age_days <= 30:
        age_score = 15
    elif age_days <= 90:
        age_score = 12
    elif age_days <= 180:
        age_score = 8
    elif age_days <= 365:
        age_score = 4
    else:
        age_score = 0

    # Competition index: 0-12
    if competition_index is None:
        comp_score = 6
    elif competition_index < 10:
        comp_score = 12
    elif competition_index <= 20:
        comp_score = 10
    elif competition_index <= 40:
        comp_score = 6
    elif competition_index <= 60:
        comp_score = 2
    else:
        comp_score = 0

    # CPC anomaly: 0-8 (high volume + low CPC = unmonetized)
    cpc_score = 0
    if avg_cpc is not None and volume > 0:
        if volume >= 1000 and avg_cpc < 0.20:
            cpc_score = 8
        elif volume >= 1000 and avg_cpc < 0.50:
            cpc_score = 5
        elif volume >= 500 and avg_cpc < 0.30:
            cpc_score = 4
        elif avg_cpc < 0.10:
            cpc_score = 3

    # Brand absence + Seeking: 0-20
    brand_seek_score = 0
    if not has_brand:
        brand_seek_score = 3
    if seeking:
        brand_seek_score += 15  # 有人在找方案 = 强供给空缺信号

    return round(min(40, age_score + comp_score + cpc_score + brand_seek_score), 1)


def compute_monetization_score(avg_cpc: Optional[float], volume: int) -> float:
    """变现潜力评分 (0-20)。"""
    # CPC level: 0-10
    if avg_cpc is None:
        cpc_score = 3
    elif avg_cpc < 0.10:
        cpc_score = 0
    elif avg_cpc < 0.50:
        cpc_score = 3
    elif avg_cpc <= 1.00:
        cpc_score = 5
    elif avg_cpc <= 3.00:
        cpc_score = 7
    elif avg_cpc <= 5.00:
        cpc_score = 9
    else:
        cpc_score = 10

    # Revenue proxy: 0-10
    if avg_cpc is not None and volume > 0:
        revenue = volume * avg_cpc
        if revenue < 50:
            rev_score = 0
        elif revenue < 500:
            rev_score = 4
        elif revenue < 2000:
            rev_score = 7
        else:
            rev_score = 10
    else:
        rev_score = 2

    return round(cpc_score + rev_score, 1)


def compute_feasibility_score(competition_index: Optional[int], age_days: Optional[int]) -> float:
    """可行性评分 (0-10)。"""
    # Competition: 0-6
    if competition_index is None:
        comp_score = 3
    elif competition_index < 20:
        comp_score = 6
    elif competition_index < 40:
        comp_score = 4
    elif competition_index < 60:
        comp_score = 2
    else:
        comp_score = 0

    # Time window: 0-4
    if age_days is None:
        time_score = 2
    elif age_days <= 90:
        time_score = 4
    elif age_days <= 180:
        time_score = 2
    else:
        time_score = 0

    return round(comp_score + time_score, 1)


# ============================================================
# 主评分函数
# ============================================================

def score_opportunity(profile: dict) -> dict:
    """
    对一个完整 profile 计算 opportunity_score。

    输入 profile 字段：
      keyword, age_days, trend, growth_pattern, volume, competition_index,
      avg_cpc, has_brand, seeking, too_early, rising_value, source_seed

    输出：原 profile + opportunity_score, sub_scores, grade, verdict, disqualified, disqualify_reason
    """
    result = dict(profile)

    disqualified, reason = check_disqualified(profile)
    result["disqualified"] = disqualified
    result["disqualify_reason"] = reason

    if disqualified:
        result["opportunity_score"] = 0
        result["sub_scores"] = {}
        result["grade"] = "X"
        result["verdict"] = f"淘汰：{reason}"
        return result

    volume = profile.get("volume", 0) or 0
    trend = profile.get("trend", "unknown")
    growth_pattern = profile.get("growth_pattern", "unknown")
    age_days = profile.get("age_days")
    competition_index = profile.get("competition_index")
    avg_cpc = profile.get("avg_cpc")
    has_brand = profile.get("has_brand", False)
    seeking = profile.get("seeking", False)

    demand = compute_demand_score(volume, trend, growth_pattern)
    vacancy = compute_vacancy_score(age_days, competition_index, avg_cpc, volume, has_brand, seeking)
    monetization = compute_monetization_score(avg_cpc, volume)
    feasibility = compute_feasibility_score(competition_index, age_days)

    total = round(demand + vacancy + monetization + feasibility, 1)

    result["opportunity_score"] = total
    result["sub_scores"] = {
        "demand": demand,
        "vacancy": vacancy,
        "monetization": monetization,
        "feasibility": feasibility,
    }

    # Grade
    if total >= 80:
        grade = "S"
    elif total >= 65:
        grade = "A"
    elif total >= 50:
        grade = "B"
    elif total >= 35:
        grade = "C"
    else:
        grade = "D"
    result["grade"] = grade

    # Verdict
    parts = []
    if age_days is not None and age_days <= 30:
        parts.append(f"超新词({age_days}天)")
    elif age_days is not None and age_days <= 90:
        parts.append(f"新词({age_days}天)")
    if seeking:
        parts.append("用户在找方案")
    if not has_brand:
        parts.append("无品牌占位")
    if competition_index is not None and competition_index < 20:
        parts.append(f"低竞争({competition_index})")
    if volume and volume >= 1000:
        parts.append(f"有量({volume})")
    result["verdict"] = "；".join(parts) if parts else "综合评估"

    return result


def rank_opportunities(scored: list[dict]) -> list[dict]:
    """按 opportunity_score 降序排列，淘汰的放最后。"""
    active = [s for s in scored if not s.get("disqualified")]
    disqualified = [s for s in scored if s.get("disqualified")]
    active.sort(key=lambda x: x.get("opportunity_score", 0), reverse=True)
    return active + disqualified


# ============================================================
# CLI
# ============================================================

def main():
    if len(sys.argv) < 2:
        print("Usage:")
        print("  python scoring.py score '<profile_json>'")
        print("  python scoring.py rank '<profiles_json>'")
        print("  python scoring.py demo")
        return

    cmd = sys.argv[1]

    if cmd == "demo":
        demo_profiles = [
            {
                "keyword": "clarity bubble",
                "age_days": 45, "trend": "rising", "growth_pattern": "sustained_rise",
                "volume": 2400, "competition_index": 8, "avg_cpc": 0.15,
                "has_brand": True, "seeking": False, "too_early": False,
                "rising_value": 5000, "source_seed": "AI humanizer",
            },
            {
                "keyword": "vibe coding xr",
                "age_days": 7, "trend": "breakout", "growth_pattern": "spike",
                "volume": 100, "competition_index": 0, "avg_cpc": None,
                "has_brand": False, "seeking": True, "too_early": False,
                "rising_value": 11500, "source_seed": "vibe coding",
            },
            {
                "keyword": "chatgpt",
                "age_days": 800, "trend": "stable", "growth_pattern": "plateau",
                "volume": 50000, "competition_index": 90, "avg_cpc": 2.50,
                "has_brand": True, "seeking": False, "too_early": False,
                "rising_value": 0, "source_seed": "AI",
            },
        ]
        results = [score_opportunity(p) for p in demo_profiles]
        ranked = rank_opportunities(results)
        for r in ranked:
            print(f"[{r['grade']}] {r['opportunity_score']:5.1f}  {r['keyword']}")
            print(f"     {r['verdict']}")
            if r.get("sub_scores"):
                s = r["sub_scores"]
                print(f"     D={s['demand']}/30 V={s['vacancy']}/40 M={s['monetization']}/20 F={s['feasibility']}/10")
            print()

    elif cmd == "score":
        profile = json.loads(sys.argv[2])
        result = score_opportunity(profile)
        print(json.dumps(result, ensure_ascii=False, indent=2))

    elif cmd == "rank":
        profiles = json.loads(sys.argv[2])
        results = [score_opportunity(p) for p in profiles]
        ranked = rank_opportunities(results)
        print(json.dumps(ranked, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
