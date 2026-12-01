"""GameHelper LangChain LCEL 并行编排引擎、SSE 进度推送与零 Key 演示模拟器。"""
import json
import logging
import queue
import re
import threading
import time
from typing import Any, Dict, List, Optional, Tuple, Type

from django.db import close_old_connections
from langchain_core.runnables import RunnableParallel
from pydantic import BaseModel

from apps.llm_registry.client import build_llm, resolve_profile_for_role
from apps.llm_registry.models import LLMProfile
from apps.proposals.models import ProposalVersion
from apps.proposals.parser import format_anchored_for_prompt

from .models import ReviewRun
from .prompts import (
    build_clarify_prompt,
    build_feasibility_prompt,
    build_gameplay_prompt,
    build_one_shot_eval_prompt,
    build_rereview_diff_prompt,
    build_synthesis_prompt,
)
from .schemas import (
    CandidateRankingItem,
    Citation,
    ClarificationOutput,
    CutItemDetail,
    DisagreementItem,
    PrototypeTask,
    ReReviewDiffSchema,
    RiskDiffItem,
    RiskItem,
    SingleRoleReview,
    SynthesisReportSchema,
)
from .validator import validate_and_ground_outputs

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# In-memory SSE Event Bus (per ReviewRun ID)
# ---------------------------------------------------------------------------
_SSE_LOCK = threading.Lock()
_SSE_SUBSCRIBERS: Dict[int, List[queue.Queue]] = {}


def publish_run_event(run_id: int, event_type: str, payload: Dict[str, Any]) -> None:
    """向所有订阅该 ReviewRun 的 SSE 客户端广播阶段事件，并持久化到 progress_log。"""
    event = {
        "event": event_type,
        "ts": round(time.time(), 3),
        **payload,
    }
    try:
        run = ReviewRun.objects.filter(id=run_id).first()
        if run is not None:
            log = list(run.progress_log or [])
            log.append(event)
            ReviewRun.objects.filter(id=run_id).update(progress_log=log)
    except Exception:
        logger.debug("Failed to persist progress_log for run %s", run_id, exc_info=True)

    with _SSE_LOCK:
        queues = list(_SSE_SUBSCRIBERS.get(run_id, []))
    for q in queues:
        try:
            q.put_nowait(event)
        except queue.Full:
            pass


def subscribe_run_events(run_id: int) -> queue.Queue:
    q: queue.Queue = queue.Queue(maxsize=100)
    with _SSE_LOCK:
        _SSE_SUBSCRIBERS.setdefault(run_id, []).append(q)
    return q


def unsubscribe_run_events(run_id: int, q: queue.Queue) -> None:
    with _SSE_LOCK:
        subs = _SSE_SUBSCRIBERS.get(run_id, [])
        if q in subs:
            subs.remove(q)
        if not subs and run_id in _SSE_SUBSCRIBERS:
            del _SSE_SUBSCRIBERS[run_id]


# ---------------------------------------------------------------------------
# Structured LLM Invocation with Fault Tolerance
# ---------------------------------------------------------------------------
def _extract_json_block(text: str) -> str:
    text = (text or "").strip()
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.DOTALL)
    if fence:
        return fence.group(1).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        return text[start : end + 1]
    return text


def _extract_usage(raw_msg: Any) -> Dict[str, int]:
    meta = getattr(raw_msg, "usage_metadata", None) or {}
    if not meta and isinstance(raw_msg, dict):
        meta = raw_msg.get("usage_metadata") or {}
    inp = int(meta.get("input_tokens") or 0)
    out = int(meta.get("output_tokens") or 0)
    tot = int(meta.get("total_tokens") or (inp + out))
    return {"input_tokens": inp, "output_tokens": out, "total_tokens": tot}


def _with_schema_instruction(prompt_messages: List[Any], schema: Type[BaseModel]) -> List[Any]:
    """为 json_mode / 纯 JSON 兜底调用追加明确的 Pydantic JSON Schema 字段约束。"""
    schema_hint = json.dumps(schema.model_json_schema(), ensure_ascii=False)
    patched = list(prompt_messages)
    last = patched[-1]
    patched[-1] = type(last)(
        content=(
            f"{last.content}\n\n"
            "【严格输出格式要求】请仅输出一个合法的纯 JSON 对象（严禁 Markdown 代码块外多余文字），"
            f"字段与类型必须严格遵循以下 JSON Schema：\n{schema_hint}"
        )
    )
    return patched


def invoke_structured_with_usage(
    llm: Any,
    prompt_messages: List[Any],
    schema: Type[BaseModel],
    supports_json_schema: bool = True,
) -> Tuple[BaseModel, Dict[str, int]]:
    """带自动重试、降级解析与 Token 统计的 LangChain 结构化输出调用。"""
    method = "json_schema" if supports_json_schema else "json_mode"
    call_messages = prompt_messages if supports_json_schema else _with_schema_instruction(prompt_messages, schema)

    try:
        structured_llm = llm.with_structured_output(schema, method=method, include_raw=True)
        bundle = structured_llm.with_retry(stop_after_attempt=2).invoke(call_messages)
        if isinstance(bundle, dict) and "parsed" in bundle:
            parsed = bundle["parsed"]
            raw_msg = bundle.get("raw")
            usage = _extract_usage(raw_msg)
            if isinstance(parsed, schema):
                return parsed, usage
            if isinstance(parsed, dict):
                return schema.model_validate(parsed), usage
            # Try manual JSON recovery from raw response before triggering fallback
            if raw_msg is not None:
                raw_text = getattr(raw_msg, "content", "")
                if raw_text:
                    recovered = json.loads(_extract_json_block(raw_text))
                    return schema.model_validate(recovered), usage
            raise ValueError(f"Structured output parsed as None: {bundle.get('parsing_error')}")
        if isinstance(bundle, schema):
            return bundle, {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
        raise ValueError(f"Unexpected bundle type: {type(bundle)}")
    except Exception as primary_err:
        logger.warning("Primary structured output (%s) failed, attempting fallback: %s", method, primary_err)
        schema_messages = _with_schema_instruction(prompt_messages, schema)
        if supports_json_schema:
            try:
                fallback_llm = llm.with_structured_output(schema, method="json_mode", include_raw=True)
                bundle = fallback_llm.invoke(schema_messages)
                if isinstance(bundle, dict) and bundle.get("parsed") is not None:
                    parsed = bundle["parsed"]
                    usage = _extract_usage(bundle.get("raw"))
                    return (
                        parsed if isinstance(parsed, schema) else schema.model_validate(parsed),
                        usage,
                    )
            except Exception:
                pass
        # Fallback 2: Raw invoke + JSON extraction + Pydantic validation
        raw_msg = llm.invoke(schema_messages)
        raw_text = getattr(raw_msg, "content", str(raw_msg))
        parsed = json.loads(_extract_json_block(raw_text))
        return schema.model_validate(parsed), _extract_usage(raw_msg)


def invoke_structured(
    llm: Any,
    prompt_messages: List[Any],
    schema: Type[BaseModel],
    supports_json_schema: bool = True,
) -> BaseModel:
    """带自动重试与降级解析的 LangChain 结构化输出调用，兼容云端 API 与本地 vLLM。"""
    parsed, _ = invoke_structured_with_usage(
        llm, prompt_messages, schema, supports_json_schema=supports_json_schema
    )
    return parsed


# ---------------------------------------------------------------------------
# Context Builder
# ---------------------------------------------------------------------------
def build_context_payload(project: Any, proposal_versions: List[ProposalVersion]) -> Dict[str, Any]:
    proposals_data = []
    for pv in proposal_versions:
        proposals_data.append(
            {
                "version_id": pv.id,
                "candidate_name": pv.candidate_name,
                "version_number": pv.version_number,
                "input_type": pv.input_type,
                "raw_content": pv.raw_content,
                "anchored_sections": pv.anchored_sections or [],
                "anchored_text": format_anchored_for_prompt(pv.anchored_sections or []),
                "clarification_qa": pv.clarification_qa or [],
            }
        )
    return {
        "project_id": project.id,
        "project_title": project.title,
        "mode": project.mode,
        "team_size": project.team_size,
        "dev_days": project.dev_days,
        "target_platform": project.target_platform,
        "extra_constraints": project.extra_constraints,
        "proposals": proposals_data,
    }


# ---------------------------------------------------------------------------
# Document-Grounded Built-In Demo Simulator (zero-API-key seamless fallback)
# ---------------------------------------------------------------------------
def _pick_citation(proposal: Dict[str, Any], keywords: List[str], fallback_idx: int = 0) -> Citation:
    sections = proposal.get("anchored_sections") or []
    cand = proposal.get("candidate_name", "主方案")
    if not sections:
        return Citation(section_id="PITCH", quote=proposal.get("raw_content", "")[:36], candidate_name=cand)

    for kw in keywords:
        for sec in sections:
            body = f"{sec.get('heading', '')} {sec.get('text', '')}"
            if kw.lower() in body.lower():
                text = str(sec.get("text", "")).replace("\n", " ").strip()
                pos = text.lower().find(kw.lower())
                if pos != -1:
                    start = max(0, pos - 8)
                    quote = text[start : start + 36].strip()
                else:
                    quote = text[:36].strip()
                return Citation(section_id=str(sec["id"]), quote=quote, candidate_name=cand)

    sec = sections[min(fallback_idx, len(sections) - 1)]
    text = str(sec.get("text", "")).replace("\n", " ").strip()
    return Citation(section_id=str(sec["id"]), quote=text[:36].strip(), candidate_name=cand)


def _simulate_clarify(ctx: Dict[str, Any]) -> ClarificationOutput:
    proposals = ctx.get("proposals", [])
    if not proposals:
        return ClarificationOutput(need_clarification=False, reason="未检测到方案文本。", questions=[])

    first = proposals[0]
    raw = first.get("raw_content", "")
    is_pitch = first.get("input_type") == "pitch" or len(raw) < 220

    if not is_pitch and len(first.get("anchored_sections", [])) >= 3:
        return ClarificationOutput(
            need_clarification=False,
            reason="策划案已包含完整章节结构与机制描述，可直接进入双视角并行评审，无需额外追问。",
            questions=[],
        )

    questions = [
        "玩家在前 3 分钟的核心操作闭环是什么？（例如：观察 → 做出 1 次决策 → 看到怎样的即时反馈）",
        f"在 {ctx['team_size']} 人 / {ctx['dev_days']} 天的硬约束下，哪个外围系统是首版绝对可以砍掉的？",
        "如果引入了 AI / NPC 或特殊系统，玩家通过哪一个具体界面或事件能直接看出它改变了局内结果？",
        "美术与内容资产（立绘/场景/剧本）准备用什么低成本方案兜底，避免卡死交付？",
    ]
    return ClarificationOutput(
        need_clarification=True,
        reason="当前输入属于简短一句话创意，缺少核心操作闭环与首版边界定义，补充以下 4 个问题可显著提高砍范围与原型任务的精准度。",
        questions=questions,
    )


def _analyze_proposal_signals(proposal: Dict[str, Any], ctx: Dict[str, Any]) -> Dict[str, Any]:
    text = proposal.get("raw_content", "") + " " + " ".join(
        qa.get("a", "") for qa in proposal.get("clarification_qa", [])
    )
    low = text.lower()
    has_ai = any(k in low for k in ["ai", "npc", "记忆", "大模型", "llm", "智能体", "agent", "对话"])
    has_multiplayer = any(k in low for k in ["联机", "多人", "pvp", "排行", "社交", "公会", "交易行"])
    has_open_scope = any(k in low for k in ["开放世界", "30个", "20个", "10个角色", "12位", "多结局", "技能树", "昼夜天气", "装修", "建造", "养成", "剧情线"])
    has_concrete_mvp = any(k in low for k in ["两位租客", "2位", "最小原型", "单场", "白盒", "验收", "首版砍掉", "暂不做", "仅保留"])
    days = int(ctx.get("dev_days", 14))
    team = int(ctx.get("team_size", 2))
    tight_budget = days <= 14 or team <= 2
    return {
        "has_ai": has_ai,
        "has_multiplayer": has_multiplayer,
        "has_open_scope": has_open_scope,
        "has_concrete_mvp": has_concrete_mvp,
        "tight_budget": tight_budget,
        "length": len(text),
    }


def _simulate_single_role(role: str, ctx: Dict[str, Any], delay: float = 0.45) -> SingleRoleReview:
    if delay > 0:
        time.sleep(delay)
    proposals = ctx.get("proposals", [])
    primary = proposals[0]
    sig = _analyze_proposal_signals(primary, ctx)
    days = ctx.get("dev_days", 14)
    team = ctx.get("team_size", 2)

    if role == "gameplay":
        score = 7 if sig["has_concrete_mvp"] else (6 if sig["has_ai"] else 5)
        if sig["has_open_scope"] and not sig["has_concrete_mvp"]:
            score = max(4, score - 1)

        strengths = [
            f"「{primary['candidate_name']}」的核心题材具备辨识度，容易在首屏建立玩家好奇心。",
            "若能把玩家决策与世界反馈压缩进单局 3~5 分钟循环，具备强试玩传播潜力。",
        ]
        if sig["has_ai"]:
            strengths.append("AI 角色记忆/决策驱动局内事件的思路切中差异化痛点，优于纯文字聊天壳。")

        risks = []
        if sig["has_ai"]:
            risks.append(
                RiskItem(
                    risk_id="G-01",
                    title="AI 行为因果黑盒化：玩家无法直观感知 NPC 记忆如何改变了局内结果",
                    severity="blocker" if not sig["has_concrete_mvp"] else "medium",
                    analysis="如果 AI 的记忆推理只停留在自由聊天文本里，而未转化为次日可见的排班/冲突/收益变化，玩家 2 分钟内就会将其视为套壳聊天机器人。",
                    citations=[_pick_citation(primary, ["记忆", "NPC", "AI", "对话", "行为"], 0)],
                )
            )
        else:
            risks.append(
                RiskItem(
                    risk_id="G-01",
                    title="核心循环反馈延迟：前 3 分钟缺乏一眼可懂的抉择与即时奖惩",
                    severity="blocker" if not sig["has_concrete_mvp"] else "high",
                    analysis="策划案偏重背景与外围系统堆叠，玩家第一次上手时缺乏明确的单步操作目标与立即可观测的结果差异。",
                    citations=[_pick_citation(primary, ["核心玩法", "玩法", "循环", "操作"], 0)],
                )
            )

        risks.append(
            RiskItem(
                risk_id="G-02",
                title="核心体验被外围系统稀释，玩家注意力分散",
                severity="high" if sig["has_open_scope"] else "medium",
                analysis="同时铺开过多养成/收集/支线系统，会导致核心机制的验证信号被噪声淹没，试玩者无法准确指出游戏到底靠什么好玩。",
                citations=[_pick_citation(primary, ["养成", "装修", "多结局", "系统", "扩展", "支线"], 1)],
            )
        )
        risks.append(
            RiskItem(
                risk_id="G-03",
                title="上手门槛与信息密度过高风险",
                severity="medium",
                analysis="初次进入局内若需要阅读大量规则或角色设定才能做出第一次有效决策，会导致 Web/独立试玩场景下首分钟流失率飙升。",
                citations=[_pick_citation(primary, ["角色", "设定", "规则", "世界观", "界面"], 2)],
            )
        )

        cuts = [
            "首版砍掉多周目多结局分支树，只保留单次核心循环的因果闭环验证",
            "首版砍掉自由装修/皮肤外观与复杂数值养成体系",
            "将多角色群像压缩为 2 位性格对立的核心角色，确保每次冲突都能被玩家一眼读懂",
        ]
        assumptions = [
            "玩家在无需阅读长教程的情况下，能在 90 秒内理解核心规则并完成首次关键决策",
            "单次决策后，次轮/次日的状态变化能被玩家准确归因到上一步干预，而非感觉像随机事件",
        ]
        return SingleRoleReview(
            role="gameplay",
            score=score,
            core_strengths=strengths,
            critical_risks=risks,
            suggested_cuts=cuts,
            key_assumptions_to_test=assumptions,
        )

    # Feasibility reviewer
    score = 8 if sig["has_concrete_mvp"] else (4 if (sig["has_open_scope"] and sig["tight_budget"]) else 5)
    if sig["has_multiplayer"] and sig["tight_budget"]:
        score = max(3, score - 1)

    strengths = [
        f"目标平台（{ctx['target_platform']}）适合轻量化白盒原型快速打包分发与收集试玩反馈。",
        "核心逻辑可先用结构化状态机 + 文本/卡片界面跑通，不必等待全套高精美术资源。",
    ]

    risks = [
        RiskItem(
            risk_id="F-01",
            title=f"工期严重超载：{team} 人 {days} 天无法消化当前系统与内容体量",
            severity="blocker" if (sig["has_open_scope"] or not sig["has_concrete_mvp"]) else "medium",
            analysis=f"在 {team} 人 / {days} 天约束下，当前方案涉及的角色数量、外围系统与资产规模极易导致第 {max(days // 2, 4)} 天陷入联调泥潭，最终只能交付不可玩的半成品。",
            citations=[_pick_citation(primary, ["角色", "系统", "美术", "内容", "工期", "功能"], 1)],
        ),
        RiskItem(
            risk_id="F-02",
            title="AI 推理延迟与结构化状态同步失控风险" if sig["has_ai"] else "核心状态机与内容资产耦合导致的返工风险",
            severity="high",
            analysis=(
                "多角色自由对话叠加长上下文记忆会导致 LLM 延迟飙升、JSON 状态解析失败及人物关系数值漂移；必须强制 JSON Schema 约束并限制单回合上下文窗口。"
                if sig["has_ai"]
                else "在核心玩法尚未经试玩验证前就同步投入大量美术/关卡/脚本资产，一旦机制大改将造成 50% 以上沉没成本。"
            ),
            citations=[_pick_citation(primary, ["AI", "模型", "记忆", "状态", "美术", "平台"], 2)],
        ),
    ]
    if sig["has_multiplayer"]:
        risks.append(
            RiskItem(
                risk_id="F-03",
                title="联机/多人同步黑洞直接击穿首版工期",
                severity="blocker",
                analysis="网络同步、断线重连、房间匹配与防作弊会吞噬小团队 60% 以上工程时间，首版必须降级为单机或异步伪联机验证核心乐趣。",
                citations=[_pick_citation(primary, ["联机", "多人", "PVP", "社交"], 0)],
            )
        )

    cuts = [
        "砍掉 80% 初始角色/关卡内容量，首版仅做 1 个标准场景 + 2 个对立角色切片",
        "砍掉实时联机/复杂经济系统与全套动态立绘，用占位图标 + 清晰状态面板替代",
        "取消自由开放式多轮闲聊，收敛为“固定节点结构化抉择 + 有限回合 LLM 结构化决策输出”",
    ]
    assumptions = [
        f"单次核心原型切片能在 {max(2, min(5, days // 3))} 天内由 {team} 人完成白盒可玩版",
        "AI 结构化输出（JSON Schema）在目标推理环境（云端或单卡 DGX Spark vLLM）下解析成功率 >= 95% 且单步耗时可控",
    ]
    return SingleRoleReview(
        role="feasibility",
        score=score,
        core_strengths=strengths,
        critical_risks=risks,
        suggested_cuts=cuts,
        key_assumptions_to_test=assumptions,
    )


def _simulate_synthesis(
    ctx: Dict[str, Any],
    gameplay: SingleRoleReview,
    feasibility: SingleRoleReview,
    delay: float = 0.4,
) -> SynthesisReportSchema:
    if delay > 0:
        time.sleep(delay)
    proposals = ctx.get("proposals", [])
    primary = proposals[0]
    days = int(ctx.get("dev_days", 14))
    proto_days = max(2, min(4, max(2, days // 4)))

    # Candidate rankings if compare mode
    rankings: List[CandidateRankingItem] = []
    recommended_cand = primary["candidate_name"]
    if ctx.get("mode") == "compare" and len(proposals) >= 2:
        scored = []
        for idx, prop in enumerate(proposals):
            sig = _analyze_proposal_signals(prop, ctx)
            g_sc = 8 if sig["has_ai"] else (7 if sig["has_concrete_mvp"] else 6)
            f_sc = 8 if sig["has_concrete_mvp"] else (6 if not sig["has_open_scope"] else 4)
            if sig["has_multiplayer"]:
                f_sc = max(3, f_sc - 2)
            total = g_sc * 0.45 + f_sc * 0.55 - idx * 0.05
            scored.append((total, g_sc, f_sc, prop, sig))
        scored.sort(key=lambda x: x[0], reverse=True)
        recommended_cand = scored[0][3]["candidate_name"]
        primary = scored[0][3]
        for rank_idx, (_, g_sc, f_sc, prop, sig) in enumerate(scored, start=1):
            v = "go_with_prototype" if (g_sc >= 7 and f_sc >= 7) else ("cut_scope_first" if f_sc >= 5 else "pivot_or_drop")
            rankings.append(
                CandidateRankingItem(
                    rank=rank_idx,
                    candidate_name=prop["candidate_name"],
                    gameplay_score=g_sc,
                    feasibility_score=f_sc,
                    verdict=v,
                    one_line_summary=(
                        f"在 {ctx['team_size']} 人 {days} 天约束下验证路径最短，最小切片即可证伪核心假设。"
                        if rank_idx == 1
                        else f"题材有亮点，但内容量或机制验证成本高于「{recommended_cand}」，建议暂缓作为备选。"
                    ),
                    top_advantage="核心循环闭环短，单局因果反馈易被玩家直观观测" if rank_idx == 1 else "题材氛围鲜明，具备一定传播话题度",
                    fatal_risk="需严防外围系统膨胀" if rank_idx == 1 else "首版内容量与工程不确定性过高，极易超期",
                )
            )

    # Merge risks with unified R-01, R-02, ... ordered by severity
    severity_order = {"blocker": 0, "high": 1, "medium": 2}
    merged_raw = list(gameplay.critical_risks) + list(feasibility.critical_risks)
    merged_raw.sort(key=lambda r: severity_order.get(r.severity, 9))
    open_risks: List[RiskItem] = []
    for idx, r in enumerate(merged_raw[:5], start=1):
        open_risks.append(
            RiskItem(
                risk_id=f"R-{idx:02d}",
                title=r.title,
                severity=r.severity,
                analysis=r.analysis,
                citations=r.citations,
            )
        )

    has_blocker = any(r.severity == "blocker" for r in open_risks)
    if has_blocker and feasibility.score <= 5:
        verdict = "cut_scope_first"
    elif feasibility.score <= 3 and gameplay.score <= 4:
        verdict = "pivot_or_drop"
    else:
        verdict = "go_with_prototype" if not has_blocker else "cut_scope_first"

    cut_details = [
        CutItemDetail(
            feature="多角色群像与完整剧情/多结局分支树",
            reason="在首版验证期会制造 3~5 倍文本与调试成本，却无法加快验证核心循环是否成立",
            revisit_condition="最小原型连续 5 位试玩者验证通过后再扩充角色池",
        ),
        CutItemDetail(
            feature="外围养成、自由装修与复杂数值经济系统",
            reason="属于后期留存放大器，首版引入只会掩盖核心玩法本身的成败信号",
            revisit_condition="核心局内循环留存达标后作为 v0.2 迭代项",
        ),
        CutItemDetail(
            feature="全套精细美术立绘与复杂动效包装",
            reason="玩法大改概率高，前期重资产投入极易沉没",
            revisit_condition="白盒原型锁定核心交互后再替换美术资产",
        ),
    ]

    disagreements = [
        DisagreementItem(
            topic="AI / 动态系统的自由度 vs. 工程可控性与工期上限",
            gameplay_stance="玩法视角认为应保留足够丰富的角色自主表达与连锁反应，否则玩家会觉得只是传统固定脚本选项，失去立项差异化。",
            feasibility_stance=f"可行性视角指出，在 {ctx['team_size']} 人 {days} 天约束下，开放式自由交互会直接引爆状态同步与幻觉 Bug，要求首版缩减为有限结构化决策节点。",
            recommended_resolution="裁判折中：首版采用「结构化状态机 + 有限节点 LLM 决策」——仅开放 1 场关键冲突与 1 次玩家干预，用真实记忆驱动次日 2 项可观测行为分支，先用 3 天原型验证玩家能否明确感知差异，再决定是否放开自由度。",
        ),
        DisagreementItem(
            topic="首版内容体量：多场景探索 vs. 单场景极简白盒切片",
            gameplay_stance="玩法视角担心单场景、双角色切片过于干瘪，试玩者可能难以体会长期经营/探索的沉浸感。",
            feasibility_stance="可行性视角坚持必须砍掉全部外围场景与多余角色，确保首周就有可运行版本交给外部试玩。",
            recommended_resolution="裁判折中：锁定单场景 + 2 名性格对立角色，但在界面顶部显性化呈现「事件因果日志（昨夜干预 → 今日行为变化）」，用高信息反馈弥补内容广度不足。",
        ),
    ]

    proto_task = PrototypeTask(
        title=f"「{recommended_cand}」最小可玩因果验证切片（{proto_days} 天白盒原型）",
        target_hypothesis="验证核心玩法循环与差异化机制：玩家做出一次关键干预后，能否在下一回合/次日直观观察到系统或 NPC 的行为改变，并能准确说出因果关系。",
        estimated_days=proto_days,
        scope_in=[
            "仅实现 1 个核心场景 + 2 个关键角色/实体的完整 1 轮冲突与结算循环",
            "提供 1 次明确的玩家干预决策入口（最多 3 个互斥策略选项或短指令）",
            "引入显性状态对比面板，清晰展示干预前后的数值/关系/行为日志差异",
            "接入结构化 JSON Schema 校验，确保核心状态更新 100% 不崩溃",
        ],
        scope_out=[
            "不做超过 2 个角色/关卡的扩展内容与多周目多结局",
            "不做精细美术立绘、复杂音效、账号登录、联机与经济养成系统",
            "不做无边界自由闲聊，所有输入均收口到关键决策节点",
        ],
        acceptance_criteria=[
            "5 名独立试玩者在无旁白口头解释的情况下，均能在 90 秒内完成首次关键决策并推进到次日/次轮结算",
            "至少 4/5 名试玩者能在结算界面准确复述“因为我刚才做了 X 干预，所以角色/系统随后产生了 Y 变化”",
            "连续跑完 20 次完整单局测试，结构化输出与状态机零报错、零死锁，单次决策反馈等待时间 <= 4 秒",
            "对同一局初始状态施加 2 种不同干预策略时，次日可观测行为结果产生 100% 可复现的差异分支",
        ],
    )

    priority_rec = (
        f"建议优先立项「{recommended_cand}」，但在正式编码前必须先按首版删减清单砍掉外围膨胀模块，用 {proto_days} 天最小白盒原型验证核心因果闭环。"
        if ctx.get("mode") == "compare"
        else (
            f"方向具备验证价值，但当前范围明显超出 {ctx['team_size']} 人 {days} 天承载上限；请先执行首版删减清单，立即启动 {proto_days} 天最小原型验证核心假设。"
            if verdict == "cut_scope_first"
            else f"核心假设清晰且范围已收敛，可直接进入 {proto_days} 天最小原型切片开发并按验收条件组织试玩证伪。"
        )
    )

    return SynthesisReportSchema(
        verdict=verdict,
        priority_recommendation=priority_rec,
        recommended_candidate=recommended_cand if ctx.get("mode") == "compare" else None,
        candidate_rankings=rankings,
        v1_cut_list=[c.feature for c in cut_details],
        v1_cut_details=cut_details,
        open_risks=open_risks,
        disagreements=disagreements,
        prototype_task=proto_task,
    )


def _simulate_rereview_diff(
    ctx: Dict[str, Any],
    previous_report: Dict[str, Any],
    delay: float = 0.35,
) -> ReReviewDiffSchema:
    if delay > 0:
        time.sleep(delay)
    proposals = ctx.get("proposals", [])
    primary = proposals[0]
    new_text = primary.get("raw_content", "")
    prev_risks = previous_report.get("open_risks", [])

    has_cut = any(k in new_text for k in ["砍掉", "暂不做", "剔除", "删减", "仅保留", "白盒", "两位", "2位"])
    has_criteria = any(k in new_text for k in ["验收", "可观测", "次日", "因果", "日志", "JSON", "Schema", "状态机"])

    tracked: List[RiskDiffItem] = []
    resolved_cnt = 0
    still_open_blocker = False

    for idx, pr in enumerate(prev_risks):
        rid = pr.get("risk_id", f"R-{idx+1:02d}")
        title = pr.get("title", "未命名风险")
        sev = pr.get("severity", "high")

        if has_cut and (idx == 0 or "工期" in title or "超载" in title or "稀释" in title):
            status = "resolved"
            evidence = "新版策划案明确删减了外围膨胀功能并收敛了首版角色/场景体量，工期边界已落回可控范围。"
            cit = _pick_citation(primary, ["砍掉", "仅保留", "两位", "2位", "白盒", "首版"], idx)
            resolved_cnt += 1
        elif has_criteria and ("AI" in title or "黑盒" in title or "同步" in title or "循环" in title):
            status = "resolved"
            evidence = "新版补充了结构化状态约束与次日可观测行为反馈机制，玩家可直观感知干预带来的结果差异。"
            cit = _pick_citation(primary, ["次日", "可观测", "因果", "JSON", "状态", "日志"], idx)
            resolved_cnt += 1
        elif has_cut or has_criteria:
            status = "partially_addressed"
            evidence = "新版对该问题已有方向性收缩，但仍建议在原型开工前补齐失败降级策略与量化试玩指标。"
            cit = _pick_citation(primary, ["验收", "测试", "原型", "降级"], idx)
        else:
            status = "still_open"
            evidence = "新版策划案未对该项风险给出明确删减边界或可验证的机制修改，问题依然悬而未决。"
            cit = _pick_citation(primary, ["玩法", "系统", "核心"], idx)
            if sev == "blocker":
                still_open_blocker = True

        tracked.append(
            RiskDiffItem(
                risk_id=rid,
                original_title=title,
                original_severity=sev,
                status=status,
                evidence_from_new_version=evidence,
                citations=[cit],
            )
        )

    new_risks: List[RiskItem] = []
    if any(k in new_text for k in ["语音", "TTS", "联机", "排行榜", "商城"]):
        new_risks.append(
            RiskItem(
                risk_id="R-NEW-01",
                title="改稿中新增了非核心外围特性（语音/联机/商业化）",
                severity="medium",
                analysis="新引入的外围特性与当前最小原型要验证的核心假设无直接关系，建议移出首版里程碑。",
                citations=[_pick_citation(primary, ["语音", "TTS", "联机", "排行榜", "商城"], 0)],
            )
        )

    ready = (not still_open_blocker) and (resolved_cnt >= max(1, len(prev_risks) // 2))
    summary = (
        f"改稿复评完成：上一轮 {len(prev_risks)} 项风险中已回应 {resolved_cnt} 项，"
        + ("所有致命阻塞项已解除，当前版本已具备启动最小原型开发条件。" if ready else "仍有关键阻塞或高危项未彻底收口，建议补齐量化边界后再开工。")
    )

    return ReReviewDiffSchema(
        summary=summary,
        tracked_risks=tracked,
        newly_introduced_risks=new_risks,
        ready_for_prototype=ready,
    )


# ---------------------------------------------------------------------------
# Public Pipeline Entrypoints
# ---------------------------------------------------------------------------
def run_clarification(version: ProposalVersion, profile: Optional[LLMProfile] = None) -> ClarificationOutput:
    """Node 1：澄清判定节点。"""
    prof = profile or resolve_profile_for_role("clarifier")
    ctx = build_context_payload(version.project, [version])

    if prof.provider == "demo_simulator" or not prof.is_live_ready:
        return _simulate_clarify(ctx)

    llm = build_llm(prof)
    messages = build_clarify_prompt(ctx)
    return invoke_structured(
        llm,
        messages,
        ClarificationOutput,
        supports_json_schema=prof.supports_json_schema,
    )


def run_parallel_review(
    gameplay_profile: LLMProfile,
    feasibility_profile: LLMProfile,
    ctx: Dict[str, Any],
    run_id: Optional[int] = None,
    usage_collector: Optional[Dict[str, Dict[str, int]]] = None,
) -> Tuple[SingleRoleReview, SingleRoleReview]:
    """Node 2：基于 LangChain RunnableParallel 的双视角独立并行评审。"""

    def _run_gameplay(payload: Dict[str, Any]) -> SingleRoleReview:
        t_start = time.perf_counter()
        if run_id:
            publish_run_event(
                run_id,
                "role_started",
                {"role": "gameplay", "model": gameplay_profile.model_name, "label": "核心玩法评审开始分析"},
            )
        usage = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
        if gameplay_profile.provider == "demo_simulator" or not gameplay_profile.is_live_ready:
            res = _simulate_single_role("gameplay", payload, delay=0.55 if run_id else 0.0)
        else:
            llm = build_llm(gameplay_profile)
            res, usage = invoke_structured_with_usage(
                llm,
                build_gameplay_prompt(payload),
                SingleRoleReview,
                supports_json_schema=gameplay_profile.supports_json_schema,
            )
        if usage_collector is not None:
            usage_collector["gameplay"] = {
                **usage,
                "latency_ms": int((time.perf_counter() - t_start) * 1000),
            }
        if run_id:
            publish_run_event(
                run_id,
                "role_completed",
                {
                    "role": "gameplay",
                    "score": res.score,
                    "risk_count": len(res.critical_risks),
                    "model": gameplay_profile.model_name,
                },
            )
        return res

    def _run_feasibility(payload: Dict[str, Any]) -> SingleRoleReview:
        t_start = time.perf_counter()
        if run_id:
            publish_run_event(
                run_id,
                "role_started",
                {"role": "feasibility", "model": feasibility_profile.model_name, "label": "制作可行性评审开始核算工期"},
            )
        usage = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
        if feasibility_profile.provider == "demo_simulator" or not feasibility_profile.is_live_ready:
            res = _simulate_single_role("feasibility", payload, delay=0.75 if run_id else 0.0)
        else:
            llm = build_llm(feasibility_profile)
            res, usage = invoke_structured_with_usage(
                llm,
                build_feasibility_prompt(payload),
                SingleRoleReview,
                supports_json_schema=feasibility_profile.supports_json_schema,
            )
        if usage_collector is not None:
            usage_collector["feasibility"] = {
                **usage,
                "latency_ms": int((time.perf_counter() - t_start) * 1000),
            }
        if run_id:
            publish_run_event(
                run_id,
                "role_completed",
                {
                    "role": "feasibility",
                    "score": res.score,
                    "risk_count": len(res.critical_risks),
                    "model": feasibility_profile.model_name,
                },
            )
        return res

    parallel_chain = RunnableParallel(
        gameplay=_run_gameplay,
        feasibility=_run_feasibility,
    )
    results = parallel_chain.invoke(ctx)
    return results["gameplay"], results["feasibility"]


def run_synthesis(
    synthesizer_profile: LLMProfile,
    ctx: Dict[str, Any],
    gameplay_review: SingleRoleReview,
    feasibility_review: SingleRoleReview,
    run_id: Optional[int] = None,
    usage_collector: Optional[Dict[str, Dict[str, int]]] = None,
) -> SynthesisReportSchema:
    """Node 3：分歧保留与裁判汇总节点。"""
    t_start = time.perf_counter()
    if synthesizer_profile.provider == "demo_simulator" or not synthesizer_profile.is_live_ready:
        return _simulate_synthesis(ctx, gameplay_review, feasibility_review, delay=0.45 if run_id else 0.0)

    llm = build_llm(synthesizer_profile)
    messages = build_synthesis_prompt(
        ctx,
        gameplay_review.model_dump(),
        feasibility_review.model_dump(),
    )
    res, usage = invoke_structured_with_usage(
        llm,
        messages,
        SynthesisReportSchema,
        supports_json_schema=synthesizer_profile.supports_json_schema,
    )
    if usage_collector is not None:
        usage_collector["synthesis"] = {
            **usage,
            "latency_ms": int((time.perf_counter() - t_start) * 1000),
        }
    return res


def run_rereview_diff(
    synthesizer_profile: LLMProfile,
    ctx: Dict[str, Any],
    previous_report: Dict[str, Any],
    new_report: SynthesisReportSchema,
    run_id: Optional[int] = None,
    usage_collector: Optional[Dict[str, Dict[str, int]]] = None,
) -> ReReviewDiffSchema:
    """Node 4：改稿复评逐条风险状态追踪节点。"""
    t_start = time.perf_counter()
    if synthesizer_profile.provider == "demo_simulator" or not synthesizer_profile.is_live_ready:
        return _simulate_rereview_diff(ctx, previous_report, delay=0.35 if run_id else 0.0)

    llm = build_llm(synthesizer_profile)
    messages = build_rereview_diff_prompt(ctx, previous_report, new_report.model_dump())
    res, usage = invoke_structured_with_usage(
        llm,
        messages,
        ReReviewDiffSchema,
        supports_json_schema=synthesizer_profile.supports_json_schema,
    )
    if usage_collector is not None:
        usage_collector["rereview_diff"] = {
            **usage,
            "latency_ms": int((time.perf_counter() - t_start) * 1000),
        }
    return res


def run_one_shot_eval(profile: LLMProfile, ctx: Dict[str, Any]) -> SynthesisReportSchema:
    """供 A/B 评测使用：单模型一次性直接输出完整报告。"""
    if profile.provider == "demo_simulator" or not profile.is_live_ready:
        g = _simulate_single_role("gameplay", ctx, delay=0.0)
        f = _simulate_single_role("feasibility", ctx, delay=0.0)
        rep = _simulate_synthesis(ctx, g, f, delay=0.0)
        # One-shot baseline typically misses explicit cross-role disagreements
        rep.disagreements = rep.disagreements[:1]
        rep.open_risks = rep.open_risks[:3]
        return rep
    llm = build_llm(profile)
    return invoke_structured(
        llm,
        build_one_shot_eval_prompt(ctx),
        SynthesisReportSchema,
        supports_json_schema=profile.supports_json_schema,
    )


def execute_review_run(
    run_id: int,
    profile_overrides: Optional[Dict[str, Any]] = None,
) -> ReviewRun:
    """执行完整的 ReviewRun 流水线（支持系统配置、用户云端密钥库及请求级 BYOK 内存覆盖）。"""
    close_old_connections()
    t0 = time.perf_counter()
    overrides = profile_overrides or {}
    run = ReviewRun.objects.select_related(
        "project", "previous_run", "gameplay_model", "feasibility_model", "synthesizer_model"
    ).get(id=run_id)
    versions = list(run.proposal_versions.all())

    try:
        # Step 1: Anchoring confirmation
        total_sections = sum(len(v.anchored_sections or []) for v in versions)
        run.status = "running"
        run.save(update_fields=["status"])
        publish_run_event(
            run_id,
            "anchoring_done",
            {
                "section_count": total_sections,
                "candidate_count": len(versions),
                "message": f"已完成文档切块，生成 {total_sections} 个 [SEC] 原文锚点",
            },
        )

        # Resolve effective profiles (BYOK / UserLLMProfile overrides take priority over DB FKs)
        gp_profile = overrides.get("gameplay") or run.gameplay_model or resolve_profile_for_role("gameplay")
        fb_profile = overrides.get("feasibility") or run.feasibility_model or resolve_profile_for_role("feasibility")
        syn_profile = overrides.get("synthesizer") or run.synthesizer_model or resolve_profile_for_role("synthesizer")

        # Only persist system LLMProfile references to FK fields; never persist BYOK keys
        update_fk = []
        if isinstance(gp_profile, LLMProfile) and run.gameplay_model_id != gp_profile.id:
            run.gameplay_model = gp_profile
            update_fk.append("gameplay_model")
        if isinstance(fb_profile, LLMProfile) and run.feasibility_model_id != fb_profile.id:
            run.feasibility_model = fb_profile
            update_fk.append("feasibility_model")
        if isinstance(syn_profile, LLMProfile) and run.synthesizer_model_id != syn_profile.id:
            run.synthesizer_model = syn_profile
            update_fk.append("synthesizer_model")
        if update_fk:
            run.save(update_fields=update_fk)

        effective_simulated = any(
            getattr(p, "provider", "") == "demo_simulator" or not getattr(p, "is_live_ready", False)
            for p in (gp_profile, fb_profile, syn_profile)
        )
        key_source = (
            "byok"
            if any(getattr(p, "source_tag", "") == "byok" for p in (gp_profile, fb_profile, syn_profile))
            else (
                "user_vault"
                if any(not isinstance(p, LLMProfile) for p in (gp_profile, fb_profile, syn_profile))
                else "system"
            )
        )

        ctx = build_context_payload(run.project, versions)
        live_usage: Dict[str, Dict[str, int]] = {}
        stage_metrics: Dict[str, Any] = {}
        total_tokens = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}

        def _acc_usage(stage_name: str, usage: Dict[str, int], duration_ms: int) -> None:
            stage_metrics[stage_name] = {"latency_ms": duration_ms, **usage}
            for k in ("input_tokens", "output_tokens", "total_tokens"):
                total_tokens[k] += int(usage.get(k, 0))

        # Step 2: Parallel Independent Review (Gameplay || Feasibility)
        t_par = time.perf_counter()
        gameplay_res, feasibility_res = run_parallel_review(
            gp_profile, fb_profile, ctx, run_id=run_id, usage_collector=live_usage
        )
        par_ms = int((time.perf_counter() - t_par) * 1000)
        est_in = max(280, sum(len(v.raw_content) for v in versions) // 2)
        if effective_simulated:
            _acc_usage(
                "gameplay",
                {"input_tokens": est_in, "output_tokens": 380, "total_tokens": est_in + 380},
                live_usage.get("gameplay", {}).get("latency_ms", par_ms),
            )
            _acc_usage(
                "feasibility",
                {"input_tokens": est_in, "output_tokens": 380, "total_tokens": est_in + 380},
                live_usage.get("feasibility", {}).get("latency_ms", par_ms),
            )
        else:
            for rk in ("gameplay", "feasibility"):
                ru = live_usage.get(rk, {})
                _acc_usage(
                    rk,
                    {
                        "input_tokens": ru.get("input_tokens", 0),
                        "output_tokens": ru.get("output_tokens", 0),
                        "total_tokens": ru.get("total_tokens", 0),
                    },
                    ru.get("latency_ms", par_ms),
                )

        # Step 3: Synthesis
        run.status = "synthesizing"
        run.save(update_fields=["status"])
        publish_run_event(
            run_id,
            "synthesizing_started",
            {"model": syn_profile.model_name, "message": "裁判节点正在对比分歧并生成最小原型任务单"},
        )
        t_syn = time.perf_counter()
        synthesis_res = run_synthesis(
            syn_profile, ctx, gameplay_res, feasibility_res, run_id=run_id, usage_collector=live_usage
        )
        syn_ms = int((time.perf_counter() - t_syn) * 1000)
        syn_u = live_usage.get("synthesis", {})
        _acc_usage(
            "synthesis",
            {"input_tokens": est_in + 620, "output_tokens": 680, "total_tokens": est_in + 1300}
            if effective_simulated
            else {
                "input_tokens": syn_u.get("input_tokens", 0),
                "output_tokens": syn_u.get("output_tokens", 0),
                "total_tokens": syn_u.get("total_tokens", 0),
            },
            syn_ms,
        )

        raw_role_dict = {
            "gameplay": gameplay_res.model_dump(),
            "feasibility": feasibility_res.model_dump(),
        }
        final_report_dict = synthesis_res.model_dump()

        # Step 4: Optional Re-review Diff
        diff_dict: Dict[str, Any] = {}
        if run.previous_run and run.previous_run.final_report:
            publish_run_event(
                run_id,
                "diffing_started",
                {"previous_run_id": run.previous_run_id, "message": "正在与上一版风险清单做逐条销项比对"},
            )
            t_diff = time.perf_counter()
            diff_res = run_rereview_diff(
                syn_profile, ctx, run.previous_run.final_report, synthesis_res, run_id=run_id, usage_collector=live_usage
            )
            diff_ms = int((time.perf_counter() - t_diff) * 1000)
            diff_u = live_usage.get("rereview_diff", {})
            _acc_usage(
                "rereview_diff",
                {"input_tokens": est_in + 500, "output_tokens": 420, "total_tokens": est_in + 920}
                if effective_simulated
                else {
                    "input_tokens": diff_u.get("input_tokens", 0),
                    "output_tokens": diff_u.get("output_tokens", 0),
                    "total_tokens": diff_u.get("total_tokens", 0),
                },
                diff_ms,
            )
            diff_dict = diff_res.model_dump()

        # Step 5: Citation Validator (Iron Rule #2)
        citation_stats = validate_and_ground_outputs(
            versions, raw_role_dict, final_report_dict, diff_dict if diff_dict else None
        )

        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        run.raw_role_outputs = raw_role_dict
        run.final_report = final_report_dict
        run.re_review_diff = diff_dict
        run.citation_stats = citation_stats
        run.token_usage = {
            **total_tokens,
            "estimated": effective_simulated,
            "key_source": key_source,
            "model_labels": {
                "gameplay": gp_profile.model_name,
                "feasibility": fb_profile.model_name,
                "synthesizer": syn_profile.model_name,
            },
            "stages": stage_metrics,
        }
        run.latency_ms = elapsed_ms
        run.status = "completed"
        run.error_message = ""
        run.save(
            update_fields=[
                "raw_role_outputs",
                "final_report",
                "re_review_diff",
                "citation_stats",
                "token_usage",
                "latency_ms",
                "status",
                "error_message",
            ]
        )

        publish_run_event(
            run_id,
            "completed",
            {
                "run_id": run_id,
                "verdict": final_report_dict.get("verdict"),
                "latency_ms": elapsed_ms,
                "has_diff": bool(diff_dict),
                "redirect_url": f"/runs/{run_id}/diff/" if diff_dict else f"/runs/{run_id}/",
            },
        )
        return run

    except Exception as exc:
        logger.exception("ReviewRun #%s failed", run_id)
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        run.status = "failed"
        run.latency_ms = elapsed_ms
        run.error_message = str(exc)
        run.save(update_fields=["status", "latency_ms", "error_message"])
        publish_run_event(run_id, "failed", {"error": str(exc)})
        return run
    finally:
        close_old_connections()


def smoke_test_profile(profile: LLMProfile) -> Dict[str, Any]:
    """对指定 LLMProfile 执行轻量连通性与 Pydantic 结构化输出冒烟测试。"""
    t0 = time.perf_counter()
    if profile.provider == "demo_simulator":
        time.sleep(0.06)
        return {
            "ok": True,
            "simulated": True,
            "latency_ms": int((time.perf_counter() - t0) * 1000),
            "method": "demo_simulator",
            "model": profile.model_name,
            "detail": "内置演示引擎就绪，可零 Key 跑通全部五段式结构化评审流程。",
        }

    if not profile.is_live_ready:
        return {
            "ok": False,
            "simulated": False,
            "latency_ms": int((time.perf_counter() - t0) * 1000),
            "method": "json_schema" if profile.supports_json_schema else "json_mode",
            "model": profile.model_name,
            "detail": f"环境变量 {profile.api_key_env or '(未设置)'} 未配置有效 API Key，无法发起真实请求。",
        }

    try:
        llm = build_llm(profile)
        probe_ctx = {
            "project_title": "Smoke Test",
            "mode": "single",
            "team_size": 2,
            "dev_days": 14,
            "target_platform": "Web",
            "extra_constraints": "Smoke Test",
            "proposals": [
                {
                    "candidate_name": "Probe",
                    "version_number": 1,
                    "input_type": "pitch",
                    "anchored_text": "[PITCH] 做一个有记忆的魔法合租经营游戏",
                    "clarification_qa": [],
                }
            ],
        }
        parsed, usage = invoke_structured_with_usage(
            llm,
            build_clarify_prompt(probe_ctx),
            ClarificationOutput,
            supports_json_schema=profile.supports_json_schema,
        )
        return {
            "ok": isinstance(parsed, ClarificationOutput),
            "simulated": False,
            "latency_ms": int((time.perf_counter() - t0) * 1000),
            "method": "json_schema" if profile.supports_json_schema else "json_mode",
            "model": profile.model_name,
            "usage": usage,
            "detail": f"结构化输出校验通过（返回 {len(parsed.questions)} 个澄清问题）。",
        }
    except Exception as exc:
        return {
            "ok": False,
            "simulated": False,
            "latency_ms": int((time.perf_counter() - t0) * 1000),
            "method": "json_schema" if profile.supports_json_schema else "json_mode",
            "model": profile.model_name,
            "detail": f"调用失败：{str(exc)[:200]}",
        }


def launch_review_run_async(
    run_id: int,
    profile_overrides: Optional[Dict[str, Any]] = None,
) -> threading.Thread:
    """在独立后台线程异步启动评审任务，立即返回给前端建立 SSE 连接。"""
    thread = threading.Thread(
        target=execute_review_run,
        args=(run_id, profile_overrides),
        name=f"review-run-{run_id}",
        daemon=True,
    )
    thread.start()
    return thread
