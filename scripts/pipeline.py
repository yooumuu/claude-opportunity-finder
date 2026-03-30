"""
Pipeline State Machine

管理发现流水线的状态和执行：
  Stage 1: SCAN    - 种子扫描，提取 rising/breakout 词
  Stage 2: PROFILE - 年龄/品牌/搜索量画像
  Stage 3: SCORE   - 机会评分（粗评）
  Stage 4: VERIFY  - SEMrush KDROI 验证（Top N 精评）
  Stage 5: REPORT  - 报告生成

每个阶段支持断点续跑：结果实时持久化，中断后可恢复。
"""

import json
import sys
from datetime import datetime
from pathlib import Path

from discovery import (
    get_active_seeds,
    plan_scan,
    process_scan_result,
    deduplicate_candidates,
    plan_profile,
    build_profile,
    detect_brand_signals,
    classify_growth_pattern,
)
from scoring import score_opportunity, rank_opportunities
from report import generate_report

# ============================================================
# 配置
# ============================================================

STATE_DIR = Path.home() / ".config" / "opportunity-finder" / "runs"

STAGES = ["scan", "profile", "score", "verify", "report", "done"]


# ============================================================
# Run 管理
# ============================================================

def _ensure_dir(run_id: str) -> Path:
    run_dir = STATE_DIR / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    return run_dir


def create_run(seeds: list[str] = None, geo: str = "us", name: str = "") -> dict:
    """创建新的 pipeline 运行。"""
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    run_id = f"{ts}_{name}" if name else ts

    if seeds is None:
        active = get_active_seeds()
        seeds = [w["word"] for w in active]

    run_meta = {
        "run_id": run_id,
        "seeds": seeds,
        "geo": geo,
        "stage": "scan",
        "created_at": datetime.now().isoformat(),
        "updated_at": datetime.now().isoformat(),
    }

    run_dir = _ensure_dir(run_id)
    (run_dir / "meta.json").write_text(json.dumps(run_meta, ensure_ascii=False, indent=2))

    return run_meta


def get_run(run_id: str) -> dict:
    """加载运行状态。"""
    meta_path = STATE_DIR / run_id / "meta.json"
    if not meta_path.exists():
        raise FileNotFoundError(f"Run {run_id} not found")
    return json.loads(meta_path.read_text())


def list_runs() -> list[dict]:
    """列出所有运行。"""
    if not STATE_DIR.exists():
        return []
    runs = []
    for d in sorted(STATE_DIR.iterdir(), reverse=True):
        meta_path = d / "meta.json"
        if meta_path.exists():
            runs.append(json.loads(meta_path.read_text()))
    return runs


def _save_meta(run_id: str, meta: dict):
    meta["updated_at"] = datetime.now().isoformat()
    (STATE_DIR / run_id / "meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2)
    )


# ============================================================
# Stage 数据 I/O
# ============================================================

def _load_stage_data(run_id: str, filename: str) -> any:
    path = STATE_DIR / run_id / filename
    if path.exists():
        return json.loads(path.read_text())
    return None


def _save_stage_data(run_id: str, filename: str, data: any):
    path = STATE_DIR / run_id / filename
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2))


# ============================================================
# Pipeline 核心：生成计划 + 处理结果
# ============================================================

def generate_stage_plan(run_id: str) -> list[dict]:
    """
    生成当前阶段需要的 MCP 调用列表。

    返回 [{action, tool, params, candidate_key, call_type?}, ...]
    tool=None 表示本地计算，不需要 MCP 调用。
    """
    meta = get_run(run_id)
    stage = meta["stage"]
    geo = meta.get("geo", "us")

    if stage == "scan":
        seeds = meta["seeds"]
        # 检查哪些种子已经扫描过
        scan_progress = _load_stage_data(run_id, "scan_progress.json") or {}
        remaining = [s for s in seeds if s not in scan_progress]
        return plan_scan(seeds=remaining, geo=geo)

    elif stage == "profile":
        candidates = _load_stage_data(run_id, "candidates.json") or []
        if not candidates:
            return []
        # 检查哪些已经画像过
        profile_progress = _load_stage_data(run_id, "profile_progress.json") or {}
        remaining = [c for c in candidates if c["keyword"] not in profile_progress]
        if not remaining:
            return []
        return plan_profile(remaining, geo=geo)

    elif stage == "score":
        return [{"action": "计算机会评分", "tool": None, "candidate_key": "score_all"}]

    elif stage == "verify":
        return _plan_verify(run_id)

    elif stage == "report":
        return [{"action": "生成报告", "tool": None, "candidate_key": "generate_report"}]

    return []


def process_stage_result(run_id: str, candidate_key: str, result: dict) -> dict:
    """
    处理一个 MCP 调用的结果。

    返回 {processed, remaining, stage_complete, message}
    """
    meta = get_run(run_id)
    stage = meta["stage"]

    if stage == "scan":
        return _process_scan(run_id, candidate_key, result, meta)
    elif stage == "profile":
        return _process_profile(run_id, candidate_key, result, meta)
    elif stage == "score":
        return _process_score(run_id)
    elif stage == "verify":
        return _process_verify(run_id, result)
    elif stage == "report":
        return _process_report(run_id, meta)

    return {"processed": 0, "remaining": 0, "stage_complete": True, "message": "未知阶段"}


def _process_scan(run_id: str, candidate_key: str, result: dict, meta: dict) -> dict:
    """处理 Stage 1 扫描结果。"""
    # 提取种子词名
    seed = candidate_key.replace("scan_", "")

    # 处理结果
    candidates = process_scan_result(seed, result)

    # 更新进度
    progress = _load_stage_data(run_id, "scan_progress.json") or {}
    progress[seed] = {
        "candidates_found": len(candidates),
        "processed_at": datetime.now().isoformat(),
    }
    _save_stage_data(run_id, "scan_progress.json", progress)

    # 累积所有候选词
    all_candidates = _load_stage_data(run_id, "all_scan_candidates.json") or []
    all_candidates.extend(candidates)
    _save_stage_data(run_id, "all_scan_candidates.json", all_candidates)

    total_seeds = len(meta["seeds"])
    processed = len(progress)
    remaining = total_seeds - processed

    # 如果所有种子都扫描完了，去重并保存最终候选词
    if remaining == 0:
        deduped = deduplicate_candidates(all_candidates, max_count=50)
        _save_stage_data(run_id, "candidates.json", deduped)

    return {
        "processed": processed,
        "remaining": remaining,
        "stage_complete": remaining == 0,
        "message": f"'{seed}' 发现 {len(candidates)} 个候选词 ({processed}/{total_seeds} seeds done)",
    }


def _process_profile(run_id: str, candidate_key: str, result: dict, meta: dict) -> dict:
    """处理 Stage 2 画像结果。"""
    progress = _load_stage_data(run_id, "profile_progress.json") or {}
    raw_results = _load_stage_data(run_id, "profile_raw.json") or {}

    # 解析 candidate_key: "age_keyword", "chain_keyword", "volume_batch_N"
    if candidate_key.startswith("age_"):
        kw = candidate_key[4:]
        if kw not in raw_results:
            raw_results[kw] = {}
        raw_results[kw]["age_result"] = result
        _save_stage_data(run_id, "profile_raw.json", raw_results)

    elif candidate_key.startswith("chain_"):
        kw = candidate_key[6:]
        if kw not in raw_results:
            raw_results[kw] = {}
        raw_results[kw]["chain_result"] = result
        _save_stage_data(run_id, "profile_raw.json", raw_results)

    elif candidate_key.startswith("volume_batch_"):
        # keyword_planner 返回批量结果
        kp_data = result
        if isinstance(kp_data, dict) and "data" in kp_data:
            kp_list = kp_data["data"]
        elif isinstance(kp_data, list):
            kp_list = kp_data
        elif isinstance(kp_data, dict):
            # 可能直接是 {keyword: {volume, ...}} 格式
            kp_list = []
            for kw_key, kw_data in kp_data.items():
                if isinstance(kw_data, dict):
                    kp_list.append({"keyword": kw_key, **kw_data})
        else:
            kp_list = []

        for item in kp_list:
            if isinstance(item, dict):
                kw = item.get("keyword", item.get("text", ""))
                if kw:
                    if kw not in raw_results:
                        raw_results[kw] = {}
                    raw_results[kw]["kp_result"] = item
        _save_stage_data(run_id, "profile_raw.json", raw_results)

    # 检查每个候选词是否已收集齐所有数据
    candidates = _load_stage_data(run_id, "candidates.json") or []
    newly_complete = 0

    for c in candidates:
        kw = c["keyword"]
        if kw in progress:
            continue
        raw = raw_results.get(kw, {})
        has_age = "age_result" in raw
        has_chain = "chain_result" in raw
        has_kp = "kp_result" in raw

        if has_age and has_chain:
            # 年龄和品牌数据到齐就可以组装（kp 可能在批量中还没到）
            profile = build_profile(
                candidate=c,
                age_result=raw.get("age_result"),
                chain_result=raw.get("chain_result"),
                kp_result=raw.get("kp_result"),
            )
            progress[kw] = profile
            newly_complete += 1

    _save_stage_data(run_id, "profile_progress.json", progress)

    total = len(candidates)
    done = len(progress)
    remaining = total - done

    return {
        "processed": done,
        "remaining": remaining,
        "stage_complete": remaining == 0,
        "message": f"画像完成 {done}/{total}" + (f" (本次新完成 {newly_complete})" if newly_complete else ""),
    }


def _process_score(run_id: str) -> dict:
    """Stage 3: 评分。"""
    progress = _load_stage_data(run_id, "profile_progress.json") or {}
    profiles = list(progress.values())

    scored = [score_opportunity(p) for p in profiles]
    ranked = rank_opportunities(scored)

    _save_stage_data(run_id, "scored.json", ranked)

    active = [r for r in ranked if not r.get("disqualified")]
    disqualified = [r for r in ranked if r.get("disqualified")]

    return {
        "processed": len(ranked),
        "remaining": 0,
        "stage_complete": True,
        "message": f"评分完成：{len(active)} 个合格机会，{len(disqualified)} 个淘汰",
    }


# ============================================================
# Stage 4: VERIFY - SEMrush KDROI 验证
# ============================================================

# 复用 seo-toolkit 的 kdroi_batch_js
SEO_TOOLKIT_PATH = Path.home() / ".claude" / "skills" / "seo-toolkit"
sys.path.insert(0, str(SEO_TOOLKIT_PATH)) if SEO_TOOLKIT_PATH.exists() else None
try:
    from scripts.kdroi import kdroi_batch_js, calculate_kdroi
except ImportError:
    def kdroi_batch_js(keywords, database="us"):
        return f"// seo-toolkit not found, cannot generate JS for {keywords}"
    def calculate_kdroi(volume, cpc, kd):
        if kd == 0: return None
        return round((volume * cpc) / kd, 2)


def _plan_verify(run_id: str, top_n: int = 10) -> list[dict]:
    """
    生成 SEMrush 验证计划。

    取评分 Top N 的非淘汰关键词，生成 kdroi_batch_js 代码。
    Claude 需要：
      1. 导航到 SEMrush (browser_navigate)
      2. 执行返回的 JS (browser_run_code → page.evaluate)
      3. 将结果传回 process_stage_result
    """
    scored = _load_stage_data(run_id, "scored.json") or []
    active = [s for s in scored if not s.get("disqualified")][:top_n]

    if not active:
        return [{"action": "无需验证（没有合格候选词）", "tool": None, "candidate_key": "verify_skip"}]

    keywords = [s["keyword"] for s in active]
    js_code = kdroi_batch_js(keywords, database="us")

    return [{
        "action": f"SEMrush KDROI 验证 ({len(keywords)} 个关键词)",
        "tool": "browser_evaluate",
        "tool_hint": "在 sem.3ue.co 页面执行以下 JS",
        "js_code": js_code,
        "keywords": keywords,
        "candidate_key": "verify_batch",
        "instructions": (
            "执行步骤（复用 seo-toolkit 的 SEMrush 认证流程）：\n"
            "1. browser_navigate 到 https://dash.3ue.co/\n"
            "2. 如需登录：填 credentials（~/.config/seo-toolkit/credentials.json）\n"
            "3. 登录后点击 SEMrush 卡片的「打开」按钮\n"
            "4. 页面跳转到 sem.3ue.co 后，执行 JS:\n"
            "   browser_run_code: async (page) => { return await page.evaluate(JS_CODE); }\n"
            "5. 将返回的 JSON 结果传给 process_stage_result(run_id, 'verify_batch', result)"
        ),
    }]


def _process_verify(run_id: str, result: dict) -> dict:
    """
    处理 SEMrush KDROI 验证结果。

    result 格式（来自 kdroi_batch_js 返回值）:
      [{"keyword": "...", "volume": N, "kd": N, "cpc": N, "kdroi": N}, ...]
    """
    scored = _load_stage_data(run_id, "scored.json") or []

    # 解析验证结果
    verify_data = []
    if isinstance(result, list):
        verify_data = result
    elif isinstance(result, dict):
        verify_data = result.get("data", result.get("result", []))
        if isinstance(verify_data, dict):
            verify_data = list(verify_data.values())

    # 建立 keyword → semrush data 映射
    semrush_map = {}
    for item in verify_data:
        if isinstance(item, dict) and "keyword" in item:
            semrush_map[item["keyword"].lower()] = item

    # 更新评分数据
    updated = 0
    for opp in scored:
        kw = opp["keyword"].lower()
        if kw in semrush_map:
            sr = semrush_map[kw]
            opp["semrush_volume"] = sr.get("volume", 0)
            opp["semrush_kd"] = sr.get("kd", 0)
            opp["semrush_cpc"] = sr.get("cpc", 0)
            opp["semrush_kdroi"] = sr.get("kdroi", 0)

            # 用真实数据重算关键分数
            real_vol = sr.get("volume", 0)
            real_kd = sr.get("kd", 0)
            real_cpc = sr.get("cpc", 0)

            if real_vol > 0:
                opp["volume"] = real_vol
                opp["volume_source"] = "semrush"
            if real_kd > 0:
                opp["competition_index"] = real_kd
            if real_cpc > 0:
                opp["avg_cpc"] = real_cpc

            # 重新评分
            from scoring import score_opportunity
            rescored = score_opportunity(opp)
            opp.update(rescored)
            updated += 1

    # 重新排序
    ranked = rank_opportunities(scored)
    _save_stage_data(run_id, "scored.json", ranked)
    _save_stage_data(run_id, "verify_result.json", verify_data)

    return {
        "processed": updated,
        "remaining": 0,
        "stage_complete": True,
        "message": f"SEMrush 验证完成：{updated}/{len(semrush_map)} 个关键词获得真实数据",
    }


def _process_report(run_id: str, meta: dict) -> dict:
    """Stage 5: 报告生成。"""
    scored = _load_stage_data(run_id, "scored.json") or []
    report_md = generate_report(scored, meta)

    report_path = STATE_DIR / run_id / "report.md"
    report_path.write_text(report_md, encoding="utf-8")

    return {
        "processed": 1,
        "remaining": 0,
        "stage_complete": True,
        "message": f"报告已生成：{report_path}",
    }


def advance_stage(run_id: str) -> str:
    """推进到下一阶段。"""
    meta = get_run(run_id)
    current = meta["stage"]
    idx = STAGES.index(current)
    if idx < len(STAGES) - 1:
        meta["stage"] = STAGES[idx + 1]
        _save_meta(run_id, meta)
    return meta["stage"]


# ============================================================
# 便捷函数
# ============================================================

def get_report(run_id: str) -> str:
    """获取报告内容。"""
    report_path = STATE_DIR / run_id / "report.md"
    if report_path.exists():
        return report_path.read_text()
    return "报告尚未生成"


def get_scored(run_id: str) -> list[dict]:
    """获取评分结果。"""
    return _load_stage_data(run_id, "scored.json") or []


def get_candidates(run_id: str) -> list[dict]:
    """获取候选词列表。"""
    return _load_stage_data(run_id, "candidates.json") or []


# ============================================================
# CLI
# ============================================================

def main():
    if len(sys.argv) < 2:
        print("Opportunity Finder Pipeline")
        print("")
        print("Usage:")
        print("  python pipeline.py create [--seeds 'w1,w2'] [--geo us] [--name tag]")
        print("  python pipeline.py list")
        print("  python pipeline.py status <run_id>")
        print("  python pipeline.py plan <run_id>")
        print("  python pipeline.py report <run_id>")
        print("")
        print(f"Data dir: {STATE_DIR}")
        return

    cmd = sys.argv[1]

    if cmd == "create":
        seeds = None
        geo = "us"
        name = ""
        i = 2
        while i < len(sys.argv):
            if sys.argv[i] == "--seeds":
                seeds = sys.argv[i + 1].split(",")
                i += 2
            elif sys.argv[i] == "--geo":
                geo = sys.argv[i + 1]
                i += 2
            elif sys.argv[i] == "--name":
                name = sys.argv[i + 1]
                i += 2
            else:
                i += 1
        run = create_run(seeds=seeds, geo=geo, name=name)
        print(json.dumps(run, ensure_ascii=False, indent=2))

    elif cmd == "list":
        runs = list_runs()
        if not runs:
            print("没有运行记录")
            return
        for r in runs:
            seeds_str = ", ".join(r.get("seeds", [])[:3])
            if len(r.get("seeds", [])) > 3:
                seeds_str += f"... (+{len(r['seeds']) - 3})"
            print(f"  {r['run_id']:30s}  stage={r['stage']:8s}  seeds=[{seeds_str}]")

    elif cmd == "status":
        run_id = sys.argv[2]
        meta = get_run(run_id)
        print(json.dumps(meta, ensure_ascii=False, indent=2))

        # 显示各阶段进度
        scan_p = _load_stage_data(run_id, "scan_progress.json") or {}
        candidates = _load_stage_data(run_id, "candidates.json") or []
        profile_p = _load_stage_data(run_id, "profile_progress.json") or {}
        scored = _load_stage_data(run_id, "scored.json") or []

        print(f"\nSCAN:    {len(scan_p)}/{len(meta.get('seeds', []))} seeds")
        print(f"候选词:   {len(candidates)}")
        print(f"PROFILE: {len(profile_p)}/{len(candidates)} profiled")
        print(f"SCORED:  {len(scored)}")

    elif cmd == "plan":
        run_id = sys.argv[2]
        plan = generate_stage_plan(run_id)
        print(json.dumps(plan, ensure_ascii=False, indent=2))

    elif cmd == "report":
        run_id = sys.argv[2]
        print(get_report(run_id))

    else:
        print(f"Unknown command: {cmd}")


if __name__ == "__main__":
    main()
