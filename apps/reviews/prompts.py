"""GameHelper 五段式 Agent 提示词工程（严格落实 5.3 节四条铁律）。"""
import json
from typing import Any, Dict, List
from langchain_core.messages import HumanMessage, SystemMessage

ANTI_SYCOPHANCY_CORE = """
【核心铁律（必须严格遵守）】
1. 反讨好原则：你的 KPI 是“帮独立游戏小团队提前避开烂尾与范围爆炸”，而不是夸奖或鼓励开发者。严禁扩写世界观、严禁把创意写成万字设定集，一切输出必须服务于“收敛、减法、证伪”。
2. 强制引用溯源：每条风险（RiskItem）必须至少附带 1 条 Citation，其中 section_id 必须严格来自输入中存在的编号（如 SEC-01、SEC-02，一句话创意填 PITCH），quote 必须是该段落中逐字截取的不超过 40 字原句，严禁编造编号或篡改原文。
3. 严守硬约束：所有判断必须紧扣团队人数、开发天数、目标平台与附加约束，不得脱离工期空谈理想化设计。
4. 可量化可验收：任何原型验收条件必须描述“玩家可观测的行为或游戏状态变化”，严禁使用“好玩”“流畅”“沉浸”“有趣”等不可量化的主观形容词。
5. 输出语言：全部使用简洁、犀利、工程化的中文。
""".strip()


def _format_constraints(ctx: Dict[str, Any]) -> str:
    return (
        f"- 项目名称：{ctx.get('project_title', '未命名项目')}\n"
        f"- 评审模式：{'多候选横向对比' if ctx.get('mode') == 'compare' else '单方案深评'}\n"
        f"- 团队规模：{ctx.get('team_size', 2)} 人\n"
        f"- 首版可投入工期：{ctx.get('dev_days', 14)} 天\n"
        f"- 目标平台：{ctx.get('target_platform', 'Web / PC')}\n"
        f"- 附加硬约束：{ctx.get('extra_constraints') or '无特别说明'}"
    )


def _format_proposals_block(ctx: Dict[str, Any]) -> str:
    proposals: List[Dict[str, Any]] = ctx.get("proposals", [])
    chunks = []
    for p in proposals:
        header = f"=== 候选方案：{p['candidate_name']} (v{p['version_number']}, 类型: {p['input_type']}) ==="
        qa_text = ""
        if p.get("clarification_qa"):
            qa_lines = [
                f"  Q: {item.get('q', '')}\n  A: {item.get('a', '（未作答）')}"
                for item in p["clarification_qa"]
            ]
            qa_text = "\n【补充澄清问答】\n" + "\n".join(qa_lines)
        chunks.append(f"{header}\n{p['anchored_text']}{qa_text}")
    return "\n\n".join(chunks)


def build_clarify_prompt(ctx: Dict[str, Any]) -> List[Any]:
    system = (
        "你是 GameHelper 的【立项澄清助手】。\n"
        "你的职责是判断当前方案是否缺失“足以翻转立项结论或原型切分方式”的关键信息。\n"
        "- 若输入是「一句话创意（pitch）」，通常需要触发 3~4 个直击要害的追问（核心循环、玩家如何感知差异、首版可砍项、最大技术/美术瓶颈）。\n"
        "- 若输入是「详细策划案（gdd）」且已写清核心玩法循环与目标体验，应直接返回 need_clarification=false，不要为了问而问；仅当缺失致命关键机制时才给 1~2 个轻量补问。\n"
        "- 绝不追问世界观背景故事、美术风格形容词等无关细节。\n"
        + ANTI_SYCOPHANCY_CORE
    )
    human = (
        f"【硬约束】\n{_format_constraints(ctx)}\n\n"
        f"【待检查方案】\n{_format_proposals_block(ctx)}\n\n"
        "请输出符合 ClarificationOutput 结构的 JSON。"
    )
    return [SystemMessage(content=system), HumanMessage(content=human)]


def build_gameplay_prompt(ctx: Dict[str, Any]) -> List[Any]:
    mode_hint = (
        "当前为【多候选横向对比模式】，请在同一组硬约束下对比所有候选方案的核心玩法潜力，指出最强候选与各候选的玩法致命伤，并在 Citation 中标明 candidate_name 与 section_id。"
        if ctx.get("mode") == "compare"
        else "当前为【单方案深评模式】，请聚焦该方案的核心玩法循环。"
    )
    system = (
        "你是 GameHelper 的【Reviewer A · 核心玩法评审专家】。\n"
        "你的视角聚焦：\n"
        "1. 核心循环（Core Loop）是否清晰闭环，前 3 分钟玩家能否上手并理解目标；\n"
        "2. 差异化假设是否成立——特别是如果引入 AI/NPC/机制创新，玩家能否在局内明确感知到行为因果与结果变化，而不是停留在后台数值或套壳对话；\n"
        "3. 哪些外围系统正在稀释核心体验，首版必须立刻砍掉；\n"
        "4. 哪 2~3 个核心玩法假设必须先做最小原型证伪。\n"
        f"{mode_hint}\n"
        "role 字段必须固定填 \"gameplay\"，risk_id 按 G-01、G-02 递增。\n"
        + ANTI_SYCOPHANCY_CORE
    )
    human = (
        f"【硬约束】\n{_format_constraints(ctx)}\n\n"
        f"【带锚点编号的方案原文】\n{_format_proposals_block(ctx)}\n\n"
        "请严格按照 SingleRoleReview Schema 输出客观、犀利的玩法评审结果。"
    )
    return [SystemMessage(content=system), HumanMessage(content=human)]


def build_feasibility_prompt(ctx: Dict[str, Any]) -> List[Any]:
    mode_hint = (
        "当前为【多候选横向对比模式】，请在同一组人力、工期、平台与算力约束下，横向评估各候选的落地风险与工期爆炸点，并在 Citation 中标明 candidate_name 与 section_id。"
        if ctx.get("mode") == "compare"
        else "当前为【单方案深评模式】，请严格按给定团队人数与天数核算交付可行性。"
    )
    system = (
        "你是 GameHelper 的【Reviewer B · 制作可行性与工程评审专家】。\n"
        "你的视角聚焦：\n"
        "1. 工期爆炸点：在给定人数与天数内，哪些系统（如多角色长期记忆、联机同步、开放世界、复杂经济/养成）必然导致延期或烂尾；\n"
        "2. 技术/算力/稳定性风险：LLM 推理延迟、结构化输出失败、状态一致性、目标平台性能瓶颈；\n"
        "3. 美术与内容量黑洞：资产数量、关卡/剧情脚本编写量、UI 界面膨胀；\n"
        "4. 首版必须砍掉哪些功能才能保住可玩版本按时交付。\n"
        f"{mode_hint}\n"
        "role 字段必须固定填 \"feasibility\"，risk_id 按 F-01、F-02 递增。\n"
        + ANTI_SYCOPHANCY_CORE
    )
    human = (
        f"【硬约束】\n{_format_constraints(ctx)}\n\n"
        f"【带锚点编号的方案原文】\n{_format_proposals_block(ctx)}\n\n"
        "请严格按照 SingleRoleReview Schema 输出客观、犀利的制作可行性评审结果。"
    )
    return [SystemMessage(content=system), HumanMessage(content=human)]


def build_synthesis_prompt(
    ctx: Dict[str, Any],
    gameplay_review: Dict[str, Any],
    feasibility_review: Dict[str, Any],
) -> List[Any]:
    compare_instruction = ""
    if ctx.get("mode") == "compare":
        compare_instruction = (
            "\n【多候选横向对比专属要求】\n"
            "- 必须填写 recommended_candidate（唯一推荐优先立项的候选名称）；\n"
            "- 必须填写 candidate_rankings，对所有候选按推荐优先级从 1 开始完整排序，给出每个候选的玩法分、可行性分、verdict、核心优势与致命风险；\n"
            "- v1_cut_list、open_risks、prototype_task 聚焦在胜出候选（recommended_candidate）上，使其可直接开工。\n"
        )
    system = (
        "你是 GameHelper 的【裁判汇总官（Synthesizer）】。\n"
        "你将同时审阅 Reviewer A（核心玩法）与 Reviewer B（制作可行性）两份独立评审报告，并作出最终立项收敛裁决。\n"
        "【裁判专属铁律】\n"
        "1. 分歧保留指令：严禁“和稀泥”或抹平冲突！凡是玩法评审想保留/增强、可行性评审要求砍掉/降级的冲突点，必须显式写入 disagreements，分别陈述双方立场与依据，并给出“用最小原型实验来裁决”的具体方案。\n"
        "2. 统一风险编号：合并去重后的 open_risks 必须按 severity（blocker > high > medium）排序，并使用统一的 R-01、R-02、R-03 编号，便于后续改稿复评追踪，且每条风险保留真实原文引用。\n"
        "3. 最小原型切片：prototype_task 必须是一个可在数天内完成（estimated_days 远小于总工期）的最小可玩切片，明确 scope_in 与 scope_out，acceptance_criteria 至少 3 条且全部为玩家可观测行为/量化状态变化。\n"
        "4. verdict 判定标准：\n"
        "   - go_with_prototype：核心假设清晰且风险可控，可立即按 prototype_task 开工验证；\n"
        "   - cut_scope_first：方向可做但当前范围超载，必须先按 v1_cut_list 砍掉高风险模块再启动原型；\n"
        "   - pivot_or_drop：核心玩法假设不成立或在硬约束下几乎无交付可能，建议换题或重做。\n"
        f"{compare_instruction}"
        + ANTI_SYCOPHANCY_CORE
    )
    human = (
        f"【硬约束】\n{_format_constraints(ctx)}\n\n"
        f"【原方案（带锚点）】\n{_format_proposals_block(ctx)}\n\n"
        f"【Reviewer A · 核心玩法独立报告】\n{json.dumps(gameplay_review, ensure_ascii=False, indent=2)}\n\n"
        f"【Reviewer B · 制作可行性独立报告】\n{json.dumps(feasibility_review, ensure_ascii=False, indent=2)}\n\n"
        "请输出严格符合 SynthesisReportSchema 的最终裁决报告。"
    )
    return [SystemMessage(content=system), HumanMessage(content=human)]


def build_rereview_diff_prompt(
    ctx: Dict[str, Any],
    previous_report: Dict[str, Any],
    new_report: Dict[str, Any],
) -> List[Any]:
    prev_risks = previous_report.get("open_risks", [])
    prev_proto = previous_report.get("prototype_task", {})
    system = (
        "你是 GameHelper 的【改稿复评 Diff 引擎】。\n"
        "开发者已根据上一轮（v1）评审意见修改了策划案并提交新版（v2）。\n"
        "你的任务是逐条核查上一轮的每一条 open_risks 在新版策划案中的销项情况：\n"
        "- resolved（已回应）：新版明确给出了可落地的删减、降级或机制方案，直接消除了该风险；\n"
        "- partially_addressed（部分缓解）：新版有所收缩或提及，但仍缺少量化边界或关键实现细节；\n"
        "- still_open（仍未解决）：新版未修改、回避问题或仅口头表态。\n"
        "要求：\n"
        "1. tracked_risks 必须覆盖上一轮的每一条 risk_id，保持 risk_id 与 original_title 一致；\n"
        "2. 每条 tracked_risks 必须引用新版文档的 [SEC-XX] 作为判定证据；\n"
        "3. 若改稿引入了新范围或新隐患，写入 newly_introduced_risks（编号从 R-NEW-01 开始）；\n"
        "4. 仅当上一轮所有 blocker 风险均不再为 still_open 时，ready_for_prototype 才可为 true。\n"
        + ANTI_SYCOPHANCY_CORE
    )
    human = (
        f"【硬约束】\n{_format_constraints(ctx)}\n\n"
        f"【上一轮遗留风险清单（v1）】\n{json.dumps(prev_risks, ensure_ascii=False, indent=2)}\n\n"
        f"【上一轮建议原型任务（v1）】\n{json.dumps(prev_proto, ensure_ascii=False, indent=2)}\n\n"
        f"【新版策划案原文（v2，带锚点）】\n{_format_proposals_block(ctx)}\n\n"
        f"【新版独立评审汇总摘要（v2）】\n{json.dumps(new_report, ensure_ascii=False, indent=2)}\n\n"
        "请严格按照 ReReviewDiffSchema 输出改稿复评比对结果。"
    )
    return [SystemMessage(content=system), HumanMessage(content=human)]


def build_one_shot_eval_prompt(ctx: Dict[str, Any]) -> List[Any]:
    """用于 A/B 评测对照组 1（single_model_one_shot）：单模型一次性直接输出完整汇总报告。"""
    system = (
        "你是独立游戏立项评审专家。请一次性完成玩法评估、工程可行性评估、首版删减与最小原型任务规划，"
        "并严格按照 SynthesisReportSchema 输出。\n"
        + ANTI_SYCOPHANCY_CORE
    )
    human = (
        f"【硬约束】\n{_format_constraints(ctx)}\n\n"
        f"【带锚点编号的方案原文】\n{_format_proposals_block(ctx)}\n\n"
        "请输出严格符合 SynthesisReportSchema 的完整报告。"
    )
    return [SystemMessage(content=system), HumanMessage(content=human)]
