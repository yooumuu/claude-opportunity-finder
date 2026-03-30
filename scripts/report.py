"""
Report Generator - Stage 4

将评分结果生成可读的 Markdown 报告。
"""

import json
import sys
from datetime import datetime
from pathlib import Path


def format_opportunity_card(rank: int, opp: dict) -> str:
    """格式化单个机会卡片。"""
    kw = opp["keyword"]
    grade = opp.get("grade", "?")
    score = opp.get("opportunity_score", 0)
    sub = opp.get("sub_scores", {})

    lines = [f"### #{rank}: {kw} — Grade {grade} ({score}/100)"]
    lines.append("")

    # 证据表
    lines.append("| 信号 | 值 | 子分 |")
    lines.append("|------|-----|------|")

    volume = opp.get("volume", 0)
    lines.append(f"| 月搜索量 | {volume:,} | Demand: {sub.get('demand', 0)}/30 |")

    age = opp.get("age_days")
    first_seen = opp.get("first_seen", "?")
    age_str = f"{age}天 (首现: {first_seen})" if age else "未知"
    lines.append(f"| 趋势年龄 | {age_str} | |")

    lines.append(f"| 趋势方向 | {opp.get('trend', '?')} | |")
    lines.append(f"| 增长形态 | {opp.get('growth_pattern', '?')} | |")

    comp = opp.get("competition_index")
    comp_str = f"{comp}/100" if comp is not None else "未知"
    lines.append(f"| 竞争指数 | {comp_str} | Vacancy: {sub.get('vacancy', 0)}/40 |")

    cpc = opp.get("avg_cpc")
    cpc_str = f"${cpc:.2f}" if cpc is not None else "未知"
    lines.append(f"| 平均CPC | {cpc_str} | Monetization: {sub.get('monetization', 0)}/20 |")

    brand = "有品牌" if opp.get("has_brand") else "无品牌"
    seeking = " + 用户在找方案" if opp.get("seeking") else ""
    lines.append(f"| 品牌信号 | {brand}{seeking} | Feasibility: {sub.get('feasibility', 0)}/10 |")

    lines.append("")

    # Verdict
    verdict = opp.get("verdict", "")
    if verdict:
        lines.append(f"**判断**：{verdict}")
        lines.append("")

    # 品牌信号详情
    brand_signals = opp.get("brand_signals", [])
    if brand_signals:
        lines.append(f"品牌信号：{', '.join(brand_signals[:3])}")
        lines.append("")

    seeking_signals = opp.get("seeking_signals", [])
    if seeking_signals:
        lines.append(f"需求信号：{', '.join(seeking_signals[:3])}")
        lines.append("")

    # 来源
    lines.append(f"*来源种子: {opp.get('source_seed', '?')} | Rising值: {opp.get('rising_value', 0)}*")
    lines.append("")

    return "\n".join(lines)


def format_comparison_matrix(opportunities: list[dict]) -> str:
    """生成对比矩阵表格。"""
    lines = ["## 对比矩阵", ""]
    lines.append("| # | 关键词 | 量 | 年龄 | 竞争 | CPC | D | V | M | F | 总分 | 等级 |")
    lines.append("|---|--------|-----|------|------|-----|---|---|---|---|------|------|")

    for i, opp in enumerate(opportunities, 1):
        kw = opp["keyword"][:25]
        vol = opp.get("volume", 0)
        age = opp.get("age_days", "?")
        comp = opp.get("competition_index", "?")
        cpc = opp.get("avg_cpc")
        cpc_str = f"${cpc:.2f}" if cpc is not None else "?"
        sub = opp.get("sub_scores", {})
        total = opp.get("opportunity_score", 0)
        grade = opp.get("grade", "?")

        lines.append(
            f"| {i} | {kw} | {vol:,} | {age} | {comp} | {cpc_str} "
            f"| {sub.get('demand', 0):.0f} | {sub.get('vacancy', 0):.0f} "
            f"| {sub.get('monetization', 0):.0f} | {sub.get('feasibility', 0):.0f} "
            f"| {total:.0f} | {grade} |"
        )

    lines.append("")
    return "\n".join(lines)


def format_disqualified_table(disqualified: list[dict]) -> str:
    """格式化淘汰词表格。"""
    if not disqualified:
        return ""

    lines = ["## 已淘汰关键词", ""]
    lines.append("| 关键词 | 原因 | 关键数据 |")
    lines.append("|--------|------|----------|")

    for opp in disqualified:
        kw = opp["keyword"]
        reason = opp.get("disqualify_reason", "?")
        vol = opp.get("volume", 0)
        age = opp.get("age_days", "?")
        lines.append(f"| {kw} | {reason} | vol={vol}, age={age}d |")

    lines.append("")
    return "\n".join(lines)


def generate_report(
    scored_opportunities: list[dict],
    run_meta: dict = None,
    max_display: int = 20,
) -> str:
    """
    生成完整的 Markdown 报告。

    scored_opportunities: 已评分的机会列表（已排序）
    run_meta: {run_id, seeds, geo, created_at}
    max_display: 最多显示几个机会详情
    """
    meta = run_meta or {}
    now = datetime.now().strftime("%Y-%m-%d %H:%M")

    active = [o for o in scored_opportunities if not o.get("disqualified")]
    disqualified = [o for o in scored_opportunities if o.get("disqualified")]

    lines = []

    # Header
    lines.append("# Opportunity Finder 报告")
    lines.append("")

    seeds_str = ", ".join(meta.get("seeds", ["N/A"]))
    lines.append(f"> 运行时间: {now}")
    lines.append(f"> 种子词: {seeds_str}")
    lines.append(f"> 地区: {meta.get('geo', 'us')}")
    lines.append(f"> 候选词扫描: {len(active) + len(disqualified)} | 合格: {len(active)} | 淘汰: {len(disqualified)}")
    lines.append("")
    lines.append("---")
    lines.append("")

    # Scoring guide
    lines.append("## 评分说明")
    lines.append("")
    lines.append("| 维度 | 满分 | 含义 |")
    lines.append("|------|------|------|")
    lines.append("| Demand (D) | /30 | 搜索量 + 趋势方向 + 增长持续性 |")
    lines.append("| Vacancy (V) | /40 | 无现有产品（年龄、竞争、CPC异常、品牌缺失）|")
    lines.append("| Monetization (M) | /20 | 变现潜力（CPC水平 + 营收空间）|")
    lines.append("| Feasibility (F) | /10 | 独立开发者可行性（低竞争 + 时间窗口）|")
    lines.append("")
    lines.append("| 等级 | 分数 | 含义 |")
    lines.append("|------|------|------|")
    lines.append("| S | 80+ | 极佳机会 |")
    lines.append("| A | 65-79 | 强机会 |")
    lines.append("| B | 50-64 | 值得调查 |")
    lines.append("| C | 35-49 | 边缘 |")
    lines.append("| D | <35 | 跳过 |")
    lines.append("")
    lines.append("---")
    lines.append("")

    # Opportunity cards
    if active:
        lines.append("## 机会详情")
        lines.append("")
        for i, opp in enumerate(active[:max_display], 1):
            lines.append(format_opportunity_card(i, opp))
            lines.append("---")
            lines.append("")

    # Comparison matrix
    if active:
        lines.append(format_comparison_matrix(active[:max_display]))

    # Disqualified
    if disqualified:
        lines.append(format_disqualified_table(disqualified))

    # Footer
    lines.append("---")
    lines.append("")
    lines.append("*Generated by opportunity-finder | Data: Google Trends + Google Ads Keyword Planner*")

    return "\n".join(lines)


# ============================================================
# CLI
# ============================================================

def main():
    if len(sys.argv) < 2:
        print("Usage:")
        print("  python report.py generate '<scored_json>' [output_path]")
        print("  python report.py demo")
        return

    cmd = sys.argv[1]

    if cmd == "demo":
        demo_data = [
            {
                "keyword": "vibe coding xr", "source_seed": "vibe coding",
                "rising_value": 11500, "is_breakout": False,
                "age_days": 7, "first_seen": "2026-03-24", "trend": "breakout",
                "growth_pattern": "sustained_rise",
                "volume": 320, "competition_index": 5, "avg_cpc": 0.08,
                "has_brand": False, "seeking": True, "too_early": False,
                "brand_signals": [], "seeking_signals": ["'best vibe coding xr'"],
                "opportunity_score": 72.5,
                "sub_scores": {"demand": 15.5, "vacancy": 35, "monetization": 12, "feasibility": 10},
                "grade": "A", "verdict": "超新词(7天)；用户在找方案；无品牌占位；低竞争(5)",
                "disqualified": False, "disqualify_reason": "",
            },
        ]
        report = generate_report(demo_data, {"seeds": ["vibe coding"], "geo": "us"})
        print(report)

    elif cmd == "generate":
        data = json.loads(sys.argv[2])
        output = sys.argv[3] if len(sys.argv) > 3 else None
        report = generate_report(data)
        if output:
            Path(output).write_text(report, encoding="utf-8")
            print(f"Report saved to {output}")
        else:
            print(report)


if __name__ == "__main__":
    main()
