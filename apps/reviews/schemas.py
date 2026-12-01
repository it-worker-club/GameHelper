"""GameHelper 核心 Pydantic 结构化输出协议（严格对齐设计文档 5.1）。"""
from typing import List, Literal, Optional
from pydantic import BaseModel, Field


class Citation(BaseModel):
    section_id: str = Field(description="原文段落编号，如 SEC-02；若是一句话创意填 PITCH")
    quote: str = Field(description="从原文中截取的不超过40字的关键原句，禁止编造")
    candidate_name: Optional[str] = Field(
        default=None,
        description="多候选对比模式下标明所属候选名称，单方案模式可留空",
    )
    verified: Optional[bool] = Field(
        default=None,
        description="由后端引用校验器填充，标识 section_id 与原文摘录是否真实匹配",
    )


class ClarificationOutput(BaseModel):
    need_clarification: bool = Field(
        description="仅当方案为简短创意或缺失足以翻转立项结论的关键硬约束时返回 True"
    )
    reason: str = Field(description="触发或跳过澄清的简短依据")
    questions: List[str] = Field(
        default_factory=list,
        max_length=4,
        description="最多 4 个高价值追问，每个问题必须能直接影响砍范围或原型设计",
    )


class RiskItem(BaseModel):
    risk_id: str = Field(description="短编号，如 R-01，便于复评追踪")
    title: str = Field(description="一针见血的风险标题")
    severity: Literal["blocker", "high", "medium"]
    analysis: str = Field(description="具体指出为何会在当前工期/人力下导致烂尾或体验崩坏")
    citations: List[Citation] = Field(default_factory=list)


class SingleRoleReview(BaseModel):
    role: Literal["gameplay", "feasibility"]
    score: int = Field(ge=1, le=10, description="1~10 分客观评分，严禁讨好给虚高分")
    core_strengths: List[str] = Field(description="真正具备验证价值的核心亮点（2~4条）")
    critical_risks: List[RiskItem] = Field(description="按严重度排序的关键风险，必须附带原文引用")
    suggested_cuts: List[str] = Field(description="首版必须砍掉的低验证价值或高风险功能")
    key_assumptions_to_test: List[str] = Field(description="投入正式研发前必须证伪的核心玩法/技术假设")


class DisagreementItem(BaseModel):
    topic: str = Field(description="双评审发生直接冲突的具体议题")
    gameplay_stance: str = Field(description="核心玩法评审的立场与依据")
    feasibility_stance: str = Field(description="制作可行性评审的立场与依据")
    recommended_resolution: str = Field(description="裁判给出的最小实验或分阶段折中裁决方案")


class PrototypeTask(BaseModel):
    title: str = Field(description="最小可玩原型切片标题")
    target_hypothesis: str = Field(description="该原型唯一要验证的核心假设")
    estimated_days: int = Field(ge=1, le=30, description="原型实现预计天数（应显著小于总工期）")
    scope_in: List[str] = Field(description="本次原型必须包含的最小机制清单")
    scope_out: List[str] = Field(description="本次原型明确不做的内容（用假数据/白盒替代）")
    acceptance_criteria: List[str] = Field(
        description="可量化的玩家可观测行为验收条件，严禁出现'好玩''流畅'等主观形容词"
    )


class CutItemDetail(BaseModel):
    feature: str = Field(description="首版要砍掉的功能名称")
    reason: str = Field(description="为何砍掉（工期黑洞/与核心假设无关）")
    revisit_condition: str = Field(default="原型验证通过后再评估", description="何时重新考虑加回")


class CandidateRankingItem(BaseModel):
    rank: int = Field(ge=1, le=10)
    candidate_name: str
    gameplay_score: int = Field(ge=1, le=10)
    feasibility_score: int = Field(ge=1, le=10)
    verdict: Literal["go_with_prototype", "cut_scope_first", "pivot_or_drop"]
    one_line_summary: str
    top_advantage: str
    fatal_risk: str


class SynthesisReportSchema(BaseModel):
    verdict: Literal["go_with_prototype", "cut_scope_first", "pivot_or_drop"]
    priority_recommendation: str = Field(description="一句话优先推荐结论与核心理由")
    recommended_candidate: Optional[str] = Field(
        default=None,
        description="多候选模式下胜出的候选方案名称",
    )
    candidate_rankings: List[CandidateRankingItem] = Field(
        default_factory=list,
        description="多候选模式下的横向对比排序表，单方案模式为空列表",
    )
    v1_cut_list: List[str] = Field(description="首版（MVP）必须删减的功能清单")
    v1_cut_details: List[CutItemDetail] = Field(
        default_factory=list,
        description="带删减理由的结构化删减明细（可选增强）",
    )
    open_risks: List[RiskItem] = Field(description="合并去重后的待解决关键风险，按 Blocker > High > Medium 排序")
    disagreements: List[DisagreementItem] = Field(
        description="严禁和稀泥，显式保留玩法与可行性视角的核心分歧"
    )
    prototype_task: PrototypeTask


class RiskDiffItem(BaseModel):
    risk_id: str = Field(description="与上一轮报告一致的风险编号，如 R-01")
    original_title: str = Field(description="上一轮风险标题")
    original_severity: Literal["blocker", "high", "medium"] = "high"
    status: Literal["resolved", "partially_addressed", "still_open"]
    evidence_from_new_version: str = Field(description="基于新版策划案的逐条判定依据")
    citations: List[Citation] = Field(default_factory=list)


class ReReviewDiffSchema(BaseModel):
    summary: str = Field(description="本轮改稿复评的总体结论")
    tracked_risks: List[RiskDiffItem] = Field(description="上一轮所有风险的逐条销项状态")
    newly_introduced_risks: List[RiskItem] = Field(
        default_factory=list,
        description="改稿后新引入的风险项",
    )
    ready_for_prototype: bool = Field(description="当前版本是否已满足进入最小原型开发的条件")
