"""将结构化立项评审报告与改稿复评 Diff 导出为规范 Markdown 文档。"""
from typing import Any, Dict, List
from apps.reviews.models import ReviewRun

VERDICT_LABELS = {
    "go_with_prototype": "GO WITH PROTOTYPE（可立即启动最小原型）",
    "cut_scope_first": "CUT SCOPE FIRST（先砍范围再开工）",
    "pivot_or_drop": "PIVOT OR DROP（建议换题或重做）",
}

STATUS_LABELS = {
    "resolved": "已回应 (Resolved)",
    "partially_addressed": "部分缓解 (Partially Addressed)",
    "still_open": "仍未解决 (Still Open)",
}


def export_report_markdown(run: ReviewRun) -> str:
    """导出完整的结构化立项评审报告为 Markdown。"""
    project = run.project
    report: Dict[str, Any] = run.final_report or {}
    raw_roles: Dict[str, Any] = run.raw_role_outputs or {}
    stats: Dict[str, Any] = run.citation_stats or {}
    versions = list(run.proposal_versions.all())

    verdict = report.get("verdict", "")
    verdict_text = VERDICT_LABELS.get(verdict, verdict or "未知")

    lines: List[str] = [
        f"# GameHelper 立项评审报告：{project.title}",
        "",
        f"> **最终裁决**：`{verdict_text}`  ",
        f"> **硬约束**：{project.team_size} 人团队 · {project.dev_days} 天工期 · 目标平台 `{project.target_platform}`"
        + (f" · 附加约束：{project.extra_constraints}" if project.extra_constraints else "") + "  ",
        f"> **评审元数据**：Run `#{run.id}` · 耗时 `{run.latency_ms}ms`"
        + (
            f" · 引用锚定核验 `{stats.get('section_accuracy', 100)}%`"
            if stats.get("total")
            else ""
        ),
        "",
        "## 1. 优先推荐结论",
        "",
        report.get("priority_recommendation", "（无）"),
        "",
    ]

    # Compare rankings table if present
    rankings = report.get("candidate_rankings") or []
    if rankings:
        lines.extend(
            [
                "## 2. 多候选同约束横向对比排序",
                "",
                "| 排名 | 候选方案 | 玩法分 | 可行性分 | 裁决 | 核心优势 | 致命风险 |",
                "| :---: | :--- | :---: | :---: | :--- | :--- | :--- |",
            ]
        )
        for r in rankings:
            lines.append(
                f"| #{r.get('rank')} | **{r.get('candidate_name')}** | {r.get('gameplay_score')}/10 | "
                f"{r.get('feasibility_score')}/10 | `{r.get('verdict')}` | {r.get('top_advantage')} | {r.get('fatal_risk')} |"
            )
        lines.append("")

    # Cut list
    lines.extend(["## 首版（MVP）必须删减清单", ""])
    cut_details = report.get("v1_cut_details") or []
    if cut_details:
        for idx, c in enumerate(cut_details, start=1):
            lines.append(f"- **CUT-{idx:02d} ~~{c.get('feature', '')}~~**：{c.get('reason', '')}")
            if c.get("revisit_condition"):
                lines.append(f"  - *加回条件*：{c['revisit_condition']}")
    else:
        for idx, item in enumerate(report.get("v1_cut_list") or [], start=1):
            lines.append(f"- **CUT-{idx:02d}** ~~{item}~~")
    lines.append("")

    # Open risks
    lines.extend(["## 关键风险雷达（附原文溯源）", ""])
    for risk in report.get("open_risks") or []:
        sev = str(risk.get("severity", "medium")).upper()
        lines.append(f"### [{risk.get('risk_id')}] ({sev}) {risk.get('title')}")
        lines.append("")
        lines.append(risk.get("analysis", ""))
        cits = risk.get("citations") or []
        if cits:
            lines.append("")
            for cit in cits:
                cand_prefix = f"{cit['candidate_name']} · " if cit.get("candidate_name") and project.mode == "compare" else ""
                lines.append(f"- 原文引用：`[{cand_prefix}{cit.get('section_id')}]` “{cit.get('quote', '')}”")
        lines.append("")

    # Disagreements
    disagreements = report.get("disagreements") or []
    if disagreements:
        lines.extend(["## 专家分歧擂台（分歧保留与裁判裁决）", ""])
        for idx, d in enumerate(disagreements, start=1):
            lines.extend(
                [
                    f"### 分歧 #{idx}：{d.get('topic')}",
                    f"- **Reviewer A（核心玩法视角）**：{d.get('gameplay_stance')}",
                    f"- **Reviewer B（制作可行性视角）**：{d.get('feasibility_stance')}",
                    f"- **裁判最小实验裁决**：{d.get('recommended_resolution')}",
                    "",
                ]
            )

    # Dual scores summary
    gp = raw_roles.get("gameplay") or {}
    fb = raw_roles.get("feasibility") or {}
    if gp or fb:
        lines.extend(["## 双视角评分摘要", ""])
        if gp:
            lines.append(f"- **核心玩法评审**：`{gp.get('score')}/10`（模型：`{run.gameplay_model.model_name if run.gameplay_model else '-'}`）")
        if fb:
            lines.append(f"- **制作可行性评审**：`{fb.get('score')}/10`（模型：`{run.feasibility_model.model_name if run.feasibility_model else '-'}`）")
        lines.append("")

    # Prototype ticket
    proto = report.get("prototype_task") or {}
    if proto:
        checked_indices = set(report.get("_checklist_done") or [])
        lines.extend(
            [
                "## 最小原型任务单（Prototype Ticket）",
                "",
                f"### {proto.get('title', '最小可玩原型')}",
                "",
                f"- **唯一验证假设**：{proto.get('target_hypothesis', '')}",
                f"- **预计原型工期**：{proto.get('estimated_days', 3)} 天",
                "",
                "#### Scope In（本次原型必须包含）",
            ]
        )
        for s in proto.get("scope_in") or []:
            lines.append(f"- {s}")
        lines.extend(["", "#### Scope Out（本次明确不做，白盒替代）"])
        for s in proto.get("scope_out") or []:
            lines.append(f"- {s}")
        lines.extend(["", "#### 可量化验收条件 (Acceptance Criteria)"])
        for idx, c in enumerate(proto.get("acceptance_criteria") or []):
            mark = "x" if idx in checked_indices else " "
            lines.append(f"- [{mark}] {c}")
        lines.append("")

    # Anchored source appendix
    if versions:
        lines.extend(["---", "", "## 附录：锚定原文索引", ""])
        for pv in versions:
            lines.append(f"### {pv.candidate_name} (v{pv.version_number})")
            for sec in pv.anchored_sections or []:
                lines.append(f"- **`[{sec.get('id')}]` {sec.get('heading')}**：{str(sec.get('text', '')).replace(chr(10), ' ')[:120]}")
            lines.append("")

    return "\n".join(lines).strip() + "\n"


def export_diff_markdown(run: ReviewRun) -> str:
    """导出改稿复评 Diff 为 Markdown 文档。"""
    project = run.project
    diff: Dict[str, Any] = run.re_review_diff or {}
    tracked = diff.get("tracked_risks") or []
    resolved = sum(1 for r in tracked if r.get("status") == "resolved")
    partial = sum(1 for r in tracked if r.get("status") == "partially_addressed")
    still_open = sum(1 for r in tracked if r.get("status") == "still_open")
    new_risks = diff.get("newly_introduced_risks") or []

    ready_text = "READY FOR PROTOTYPE（已满足原型开工条件）" if diff.get("ready_for_prototype") else "STILL BLOCKED（仍有关键阻塞未收口）"

    lines: List[str] = [
        f"# GameHelper 改稿复评 Diff：{project.title}",
        "",
        f"> **复评判定**：`{ready_text}`  ",
        f"> **风险销项统计**：已解决 `{resolved}` / 部分缓解 `{partial}` / 仍未解决 `{still_open}` / 新增风险 `{len(new_risks)}`",
        "",
        "## 总体复评摘要",
        "",
        diff.get("summary", "（无）"),
        "",
        "## 上一轮遗留风险逐条流转",
        "",
        "| 编号 | 上一轮风险 | 原级别 | 复评状态 | 新版核验依据与引用 |",
        "| :--- | :--- | :---: | :--- | :--- |",
    ]

    for item in tracked:
        cits = " ".join(f"`[{c.get('section_id')}]`" for c in (item.get("citations") or []))
        status_label = STATUS_LABELS.get(item.get("status", ""), item.get("status", ""))
        evidence = str(item.get("evidence_from_new_version", "")).replace("|", "\\|")
        title = str(item.get("original_title", "")).replace("|", "\\|")
        lines.append(
            f"| `{item.get('risk_id')}` | {title} | `{item.get('original_severity', 'high').upper()}` | **{status_label}** | {evidence} {cits} |"
        )

    if new_risks:
        lines.extend(["", "## 改稿新引入的风险项 (New)", ""])
        for r in new_risks:
            cits = " ".join(f"`[{c.get('section_id')}]`" for c in (r.get("citations") or []))
            lines.append(f"- **`{r.get('risk_id')}` ({str(r.get('severity', 'medium')).upper()}) {r.get('title')}**：{r.get('analysis')} {cits}")

    return "\n".join(lines).strip() + "\n"
