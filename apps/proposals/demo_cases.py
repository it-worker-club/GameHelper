"""内置脱敏示范案例库（《魔法合租屋》v1 初评、v1→v2 复评、三候选横向对比）。"""
from typing import Any, Dict, Tuple
from apps.llm_registry.client import ensure_default_profiles, resolve_profile_for_role
from apps.proposals.models import Project, ProposalVersion
from apps.proposals.parser import anchor_document
from apps.reviews.models import ReviewRun
from apps.reviews.validator import validate_and_ground_outputs

MAGIC_SHAREHOUSE_V1_TEXT = """# 《魔法合租屋》立项初稿 (v1)

## 项目概述与核心卖点
玩家扮演一栋奇幻公寓的房东，管理 12 位拥有独立大模型长期记忆与情绪系统的魔法租客（精灵炼金师、失眠吸血鬼、社恐猫娘占卜师等）。租客之间会全天候自由对话、交友、吵架、恋爱，并演化出完全开放的动态剧情。

## 核心玩法循环
每天分为早、中、晚、深夜四个时段。玩家可以自由进入公寓的 8 个房间偷听租客聊天，随时输入任意自然语言与租客无限轮对话，同时需要管理房租、水电魔力值、家具装修、魔法草药种植、黑市拍卖行以及街道探索任务。

## AI NPC 与记忆系统设计
每位租客接入向量数据库存储终身记忆，每分钟自动总结一次情感图谱与八卦传播链。夜间系统让 12 位租客自由两两结对发起多轮对话，自动生成全新的个人支线任务和 6 种不同结局。

## 美术、界面与交付计划
计划制作 12 位角色每人 6 套动态 Live2D 差分立绘、8 套昼夜天气变化的公寓全景图、自定义拖拽家具装修界面。团队共 2 人（1 程序 + 1 策划兼美术外包协调），希望 14 天内做出公开可玩的 Web 体验版并支持好友联机互访。"""

MAGIC_SHAREHOUSE_V2_TEXT = """# 《魔法合租屋》收敛改稿版 (v2)

## 方案收敛声明（回应 v1 评审）
接受首版删减建议：砍掉 12 位角色群像、全天候自由闲聊、家具装修、草药种植、黑市拍卖、Live2D 立绘以及好友联机互访。首版（14 天 / 2 人团队）仅聚焦验证一个核心假设——「AI 租客的记忆与决策会真实改变次日公寓经营结果，且玩家能一眼看出因果」。

## 最小核心循环（两位租客 + 一场夜间冲突）
首版仅保留 2 位性格对立的核心租客（熬夜炼金师「莱恩」与喜静吸血鬼「薇拉」）及 1 个公共客厅场景。每天收敛为 3 个固定阶段：
1. 夜间冲突触发：两位租客因使用公共客厅爆发具体矛盾（炼金炸炉噪音 vs 午夜冥想）。
2. 房东关键干预：玩家从 3 个互斥方案中选择其一（分配错峰时段 / 偏袒一方给予补贴 / 强制关灯罚款），并可附带 1 句 40 字以内调停理由。
3. 次日可观测结算：两位租客结合昨晚记忆与好感变化，通过结构化 JSON Schema 输出次日行动（按时交租、主动打扫、故意破坏公共设施或递交退租警告）。

## 技术兜底与因果显性化界面
放弃向量库与自由无限闲聊，改为轻量结构化记忆条目（最近 3 轮事件摘要），接入单台 DGX Spark 本地 vLLM + Qwen 强制 json_schema 输出，单回合延迟控制在 3 秒以内，解析失败自动回退规则模板。
在次日结算面板顶部新增「因果追踪卡片」，明确对照展示“昨夜房东干预 → 租客记忆写入 → 今日具体行为与租金变动”，避免 AI 推理沦为黑盒。

## 白盒原型验收标准（第 4 天里程碑）
使用免费静态像素头像与简洁文字卡片跑通 3 天周期白盒原型：
- 5 名试玩者在无口头引导下 90 秒内完成第 1 晚调停并看到次日行为变动；
- 至少 4/5 试玩者能准确复述“因为昨晚我偏袒/错峰安排了 X，所以今天租客做出了 Y 行为”；
- 连续运行 20 局不同干预策略，次日行为分支 100% 产生可复现差异且 JSON 零报错。"""

HORROR_STORE_TEXT = """# 《怪谈便利店》候选方案

## 核心卖点与规则循环
玩家扮演深夜 24 小时便利店值班店员，根据店长留下的《深夜守则》识别伪装成人类的怪谈异常体。每晚接待 8 位顾客，玩家在 30 秒内通过 3 轮 AI 动态盘问决定「正常结账」「拒售驱离」或「触发隐藏道具」。

## 系统规划与内容体量
规划 5 个夜晚共 40 位定制顾客、12 条动态变化规则纸条、恐怖音效与 Jumpscare 动画、理智值（SAN）系统、店内多视角监控切换与 4 种真假结局。

## 制作瓶颈
2 人团队 14 天交付 Web 版。无专职恐怖原画师，拟靠 AI 批量生图制作 40 位顾客正常/异变双形态立绘，并实时调用云端大模型生成顾客诡异破绽台词。"""

MEMORY_TOWN_TEXT = """# 《记忆小镇》候选方案

## 核心卖点与叙事框架
玩家扮演失忆的记忆修复师，在一座被迷雾笼罩的小镇里探索 10 个开放地标，与 15 位记忆碎片化的镇民对话，拼凑出小镇消失真相并改写不同镇民的记忆。

## 核心玩法与交互
玩家可在小镇地图自由漫游、收集 50 件记忆遗物、进入镇民潜意识解谜副本，使用大模型自由对话引导镇民回忆关键线索，并触发分支剧情网。

## 制作约束与现状
2 人团队 14 天交付 Web 版。需大量世界观文案、地图探索交互、解谜关卡设计与跨 NPC 记忆一致性校验，目前尚无具体单局循环拆解。"""


DEMO_CATALOG = [
    {
        "slug": "magic-sharehouse-v1",
        "title": "《魔法合租屋》v1 初评",
        "subtitle": "典型范围爆炸案例 · CUT SCOPE FIRST",
        "badge": "初评演示",
    },
    {
        "slug": "magic-sharehouse-v2",
        "title": "《魔法合租屋》v1 → v2 复评",
        "subtitle": "改稿销项闭环 · 风险逐条 Diff",
        "badge": "复评 Diff",
    },
    {
        "slug": "compare-three-ideas",
        "title": "三候选横向对比（合租屋 vs 怪谈 vs 小镇）",
        "subtitle": "同一组硬约束下 PK 选型",
        "badge": "多候选对比",
    },
]


def _create_magic_v1() -> Tuple[Project, ProposalVersion, ReviewRun]:
    existing_proj = Project.objects.filter(demo_slug="magic-sharehouse-v1").first()
    if existing_proj:
        v1 = existing_proj.versions.filter(version_number=1).first()
        run = existing_proj.review_runs.filter(previous_run__isnull=True, status="completed").first()
        if v1 and run:
            return existing_proj, v1, run

    ensure_default_profiles()
    gp = resolve_profile_for_role("gameplay")
    fb = resolve_profile_for_role("feasibility")
    syn = resolve_profile_for_role("synthesizer")

    project = Project.objects.create(
        title="《魔法合租屋》立项评审",
        mode="single",
        team_size=2,
        dev_days=14,
        target_platform="Web / PC",
        extra_constraints="1 程序 + 1 策划，无专职美术；需支持魔搭创空间或单台 DGX Spark 部署",
        demo_slug="magic-sharehouse-v1",
    )
    itype, sections = anchor_document(MAGIC_SHAREHOUSE_V1_TEXT, "gdd")
    v1 = ProposalVersion.objects.create(
        project=project,
        candidate_name="魔法合租屋",
        version_number=1,
        input_type=itype,
        raw_content=MAGIC_SHAREHOUSE_V1_TEXT,
        anchored_sections=sections,
    )

    raw_roles: Dict[str, Any] = {
        "gameplay": {
            "role": "gameplay",
            "score": 6,
            "core_strengths": [
                "「魔法房东管理有记忆的奇幻租客」题材辨识度高，天然自带冲突戏剧张力。",
                "若能让租客记忆驱动次日公寓经营事件，可与传统纯聊天套壳 AI 游戏拉开差距。",
            ],
            "critical_risks": [
                {
                    "risk_id": "G-01",
                    "title": "自由无限闲聊沦为“聊天机器人壳”，玩家无法感知 AI 记忆改变了局内经营结果",
                    "severity": "blocker",
                    "analysis": "全天候偷听 + 任意自然语言无限轮对话缺乏明确抉择节点，玩家聊完几句后看不到清晰的状态因果与胜负反馈，极易在前 3 分钟流失。",
                    "citations": [
                        {"section_id": "SEC-02", "quote": "随时输入任意自然语言与租客无限轮对话"},
                        {"section_id": "SEC-03", "quote": "夜间系统让 12 位租客自由两两结对发起多轮对话"},
                    ],
                },
                {
                    "risk_id": "G-02",
                    "title": "6 大外围经营系统堆叠严重稀释核心玩法信号",
                    "severity": "high",
                    "analysis": "同时塞入房租、水电、装修、草药种植、黑市拍卖与街道探索，导致试玩者无法聚焦“AI 记忆驱动经营”这一唯一核心假设。",
                    "citations": [
                        {"section_id": "SEC-02", "quote": "家具装修、魔法草药种植、黑市拍卖行以及街道探索任务"},
                    ],
                },
            ],
            "suggested_cuts": [
                "砍掉草药种植、黑市拍卖行、家具装修与街道探索，全部与 AI 记忆核心假设无关",
                "砍掉 6 种多结局与 12 位群像，聚焦 2 位高冲突性格租客把戏剧张力拉满",
            ],
            "key_assumptions_to_test": [
                "玩家作为房东调停 1 次夜间冲突后，次日是否能直观看到租客行为变化并准确归因",
                "有限结构化抉择 + 短句调停是否比无限自由聊天带来更强的掌控感",
            ],
        },
        "feasibility": {
            "role": "feasibility",
            "score": 3,
            "core_strengths": [
                "Web 目标平台便于快速迭代文字/卡片式白盒原型并直接收集外部试玩反馈。",
            ],
            "critical_risks": [
                {
                    "risk_id": "F-01",
                    "title": "12 角色 Live2D + 8 场景 + 好友联机在 2 人 14 天内 100% 烂尾",
                    "severity": "blocker",
                    "analysis": "仅 12×6=72 套差分立绘协调与联机互访同步就足以吞噬整个 14 天工期，且团队无专职美术，按初稿开工第 5 天就会陷入全面延期。",
                    "citations": [
                        {"section_id": "SEC-04", "quote": "12 位角色每人 6 套动态 Live2D 差分立绘、8 套昼夜天气变化"},
                        {"section_id": "SEC-04", "quote": "希望 14 天内做出公开可玩的 Web 体验版并支持好友联机互访"},
                    ],
                },
                {
                    "risk_id": "F-02",
                    "title": "12 租客每分钟向量检索 + 自由结对多轮对话导致算力/延迟与状态崩溃",
                    "severity": "blocker",
                    "analysis": "12 位 NPC 夜间自由两两对话每轮至少触发数十次 LLM 推理，不仅在单台 DGX Spark 上延迟爆炸，而且缺乏 Schema 约束极易产生幻觉支线与关系数值错乱。",
                    "citations": [
                        {"section_id": "SEC-03", "quote": "每位租客接入向量数据库存储终身记忆，每分钟自动总结"},
                    ],
                },
            ],
            "suggested_cuts": [
                "首版砍掉全部 Live2D 与 8 个房间全景图，用静态头像 + 单客厅卡片界面兜底",
                "砍掉向量数据库与好友联机，改为 JSON 轻量记忆条目 + 单机回合制状态机",
            ],
            "key_assumptions_to_test": [
                "单台 DGX Spark (vLLM + Qwen) 强制 json_schema 输出租客次日行为的成功率与单步耗时",
            ],
        },
    }

    final_report: Dict[str, Any] = {
        "verdict": "cut_scope_first",
        "priority_recommendation": "题材与 AI 记忆差异化值得验证，但初稿存在致命范围膨胀（12 角色 + 6 外围系统 + Live2D + 联机）。必须先砍掉 85% 外围功能，用 4 天做出「2 位租客 + 1 场夜间冲突 + 次日行为变化可观测」白盒切片证伪核心假设。",
        "recommended_candidate": None,
        "candidate_rankings": [],
        "v1_cut_list": [
            "12 位角色群像与 72 套 Live2D 动态立绘（收敛为 2 位核心租客 + 静态占位头像）",
            "家具装修、魔法草药种植、黑市拍卖行与街道探索系统",
            "向量数据库终身记忆与每分钟后台情绪图谱总结",
            "全天候 8 房间偷听与无限轮自由闲聊入口",
            "好友联机互访与 6 种多周目分支结局",
        ],
        "v1_cut_details": [
            {
                "feature": "12 位租客群像与 72 套 Live2D 差分立绘",
                "reason": "2 人团队无专职美术，14 天内光资产整合就会拖垮全项目；2 位性格对立角色已足够验证记忆因果。",
                "revisit_condition": "白盒原型验证 5 名试玩者通过后，再按单角色 2 天节奏扩充至 4 人。",
            },
            {
                "feature": "家具装修、草药种植、黑市拍卖行与街道探索",
                "reason": "与「AI 记忆改变经营」核心假设零相关，反而分散玩家前 3 分钟注意力。",
                "revisit_condition": "核心循环次日留存与因果感知达标后作为 v0.2 商业化/长线内容评估。",
            },
            {
                "feature": "向量数据库与 12 租客夜间自由两两无限对话",
                "reason": "算力开销与状态幻觉失控，单回合等待超过 15 秒将直接毁掉 Web 试玩体验。",
                "revisit_condition": "改用最近 3 轮结构化记忆 JSON；仅当单局超过 30 天长周期时再引入向量检索。",
            },
            {
                "feature": "好友联机互访系统",
                "reason": "联机同步与鉴权会吃掉 40% 以上程序工期，对核心玩法证伪毫无帮助。",
                "revisit_condition": "单机可玩闭环获外部好评后再考虑异步榜单/分享码。",
            },
        ],
        "open_risks": [
            {
                "risk_id": "R-01",
                "title": "资产与联机范围爆炸：12 角色 Live2D + 8 场景 + 联机互访击穿 2 人 14 天工期",
                "severity": "blocker",
                "analysis": "当前资产与工程体量至少需要 6 人团队 2 个月，2 人 14 天必然无法交付可玩闭环。",
                "citations": [
                    {"section_id": "SEC-04", "quote": "12 位角色每人 6 套动态 Live2D 差分立绘、8 套昼夜天气变化"},
                    {"section_id": "SEC-04", "quote": "希望 14 天内做出公开可玩的 Web 体验版并支持好友联机互访"},
                ],
            },
            {
                "risk_id": "R-02",
                "title": "AI 记忆因果黑盒：自由无限闲聊无法让玩家清晰感知 NPC 决策改变了经营结果",
                "severity": "blocker",
                "analysis": "若没有结构化的冲突事件与次日行为对比反馈，玩家只会把游戏当成普通 AI 聊天框。",
                "citations": [
                    {"section_id": "SEC-02", "quote": "随时输入任意自然语言与租客无限轮对话"},
                ],
            },
            {
                "risk_id": "R-03",
                "title": "多 Agent 后台自由对话引发推理延迟爆炸与状态幻觉",
                "severity": "blocker",
                "analysis": "12 位租客每分钟向量检索并自由生成支线任务，在单卡推理下必然超时且破坏游戏状态一致性。",
                "citations": [
                    {"section_id": "SEC-03", "quote": "每位租客接入向量数据库存储终身记忆，每分钟自动总结"},
                    {"section_id": "SEC-03", "quote": "夜间系统让 12 位租客自由两两结对发起多轮对话"},
                ],
            },
            {
                "risk_id": "R-04",
                "title": "6 大外围经营系统并存导致前 3 分钟上手门槛过高",
                "severity": "high",
                "analysis": "装修、种草药、拍卖行与探索任务同时曝光会掩盖“房东调停租客冲突”的主轴。",
                "citations": [
                    {"section_id": "SEC-02", "quote": "家具装修、魔法草药种植、黑市拍卖行以及街道探索任务"},
                ],
            },
        ],
        "disagreements": [
            {
                "topic": "玩家与租客的交互形式：开放自然语言对话 vs. 固定结构化调停选项",
                "gameplay_stance": "玩法视角担心纯点击固定选项会削弱“AI 原生”惊喜感，建议保留玩家输入一句简短调停理由的自由度。",
                "feasibility_stance": "可行性视角认为开放自然语言极易导致 Prompt 注入、输出格式崩坏与状态不可控，强烈建议首版只做 3 选 1 互斥按钮。",
                "recommended_resolution": "裁判折中：采用「3 个互斥结构化决策按钮 + 可选 40 字以内简短调停附言」。结构化按钮决定核心规则走向，附言通过严格 JSON Schema 影响租客情绪与次日台词，既保住 AI 惊喜感又锁死状态安全。",
            },
            {
                "topic": "租客记忆深度：长期向量记忆库 vs. 最近 3 轮结构化摘要",
                "gameplay_stance": "玩法视角希望租客能记住早期的恩怨，形成跨天情感反转。",
                "feasibility_stance": "可行性视角指出 14 天工期内搭建向量库与检索调优收益极低，且 3~5 天短局根本用不到长期检索。",
                "recommended_resolution": "裁判折中：首版采用 3~5 轮轻量 JSON 记忆数组直接注入 Prompt（零向量库开销），并在 UI 上显性展示“租客记住了什么”，待单局时长拉长至 15 天以上再评估向量检索。",
            },
        ],
        "prototype_task": {
            "title": "《魔法合租屋》最小因果验证切片：2 位租客 × 1 场夜间冲突 × 次日行为变化",
            "target_hypothesis": "检验核心假设：玩家作为房东调停两位租客的夜间冲突后，AI 租客的记忆和决策会真实改变次日经营结果，且玩家能一眼看出变化原因。",
            "estimated_days": 4,
            "scope_in": [
                "2 位性格对立租客（熬夜炼金师「莱恩」vs 喜静吸血鬼「薇拉」）与 1 个公共客厅文本/卡片场景",
                "1 场固定夜间活动冲突（午夜炼金噪音 vs 冥想休息）与 1 次房东干预（3 个互斥方案 + 40 字以内理由）",
                "单回合结构化 JSON Schema 决策推理：写入记忆并输出次日可观测行为（准时交租/打扫/破坏设施/退租预警）",
                "次日结算页「因果追踪卡片」：左右对照展示昨夜干预与今日租客行为变化原因",
            ],
            "scope_out": [
                "不做其余 10 位租客、Live2D 立绘、8 房间全景与昼夜天气系统",
                "不做草药种植、家具装修、黑市拍卖行、街道探索与好友联机",
                "不做向量数据库与全天候无限自由闲聊",
            ],
            "acceptance_criteria": [
                "5 名首次接触的试玩者在无口头讲解下，均能在 90 秒内理解冲突并完成第 1 晚房东干预",
                "至少 4/5 名试玩者在看到次日结算后，能准确说出租客行为变化是由昨晚哪一项房东干预引起的",
                "对同一初始局面分别执行「错峰安排」与「偏袒一方」两种策略，次日租客关系与经营收入 100% 产生可复现的不同结果",
                "连续执行 20 次完整夜间调停 → 次日结算流程，JSON Schema 结构化解析成功率 100% 且单次响应 <= 3.5 秒",
            ],
        },
    }

    citation_stats = validate_and_ground_outputs([v1], raw_roles, final_report)

    run = ReviewRun.objects.create(
        project=project,
        eval_tag="multi_model",
        gameplay_model=gp,
        feasibility_model=fb,
        synthesizer_model=syn,
        status="completed",
        raw_role_outputs=raw_roles,
        final_report=final_report,
        citation_stats=citation_stats,
        latency_ms=3420,
        progress_log=[
            {"event": "anchoring_done", "section_count": len(sections), "message": f"已完成切块，生成 {len(sections)} 个 [SEC] 锚点"},
            {"event": "role_completed", "role": "gameplay", "score": 6, "risk_count": 2},
            {"event": "role_completed", "role": "feasibility", "score": 3, "risk_count": 2},
            {"event": "completed", "verdict": "cut_scope_first", "latency_ms": 3420},
        ],
    )
    run.proposal_versions.add(v1)
    return project, v1, run


def _create_magic_v2() -> Tuple[Project, ProposalVersion, ReviewRun]:
    project, v1, run_v1 = _create_magic_v1()
    existing_v2 = project.versions.filter(version_number=2).first()
    existing_run_v2 = project.review_runs.filter(previous_run=run_v1, status="completed").first()
    if existing_v2 and existing_run_v2:
        return project, existing_v2, existing_run_v2

    gp = resolve_profile_for_role("gameplay")
    fb = resolve_profile_for_role("feasibility")
    syn = resolve_profile_for_role("synthesizer")

    itype, sections = anchor_document(MAGIC_SHAREHOUSE_V2_TEXT, "gdd")
    v2 = ProposalVersion.objects.create(
        project=project,
        candidate_name="魔法合租屋",
        version_number=2,
        input_type=itype,
        raw_content=MAGIC_SHAREHOUSE_V2_TEXT,
        anchored_sections=sections,
    )

    raw_roles: Dict[str, Any] = {
        "gameplay": {
            "role": "gameplay",
            "score": 8,
            "core_strengths": [
                "收敛为「2 位对立租客 + 1 场夜间冲突 + 次日行为变化」，核心因果信号极其清晰。",
                "新增「因果追踪卡片」直接击中 AI 游戏黑盒痛点，极大提升试玩理解效率。",
            ],
            "critical_risks": [
                {
                    "risk_id": "G-01",
                    "title": "第 2~3 晚若冲突模板重复，容易出现新鲜感衰减",
                    "severity": "medium",
                    "analysis": "首晚噪音冲突设计清晰，但 3 天原型周期内需确保第 2 晚事件承接第 1 晚遗留后果，而非机械重复同一矛盾。",
                    "citations": [
                        {"section_id": "SEC-02", "quote": "两位租客因使用公共客厅爆发具体矛盾（炼金炸炉噪音 vs 午夜冥想）"},
                    ],
                },
            ],
            "suggested_cuts": [
                "3 天白盒原型中暂不做租客随机心情波动，确保所有次日变化 100% 可归因到玩家决策",
            ],
            "key_assumptions_to_test": [
                "玩家连续体验 3 天周期后，是否会主动调整调停策略去试探两位租客的底线",
            ],
        },
        "feasibility": {
            "role": "feasibility",
            "score": 9,
            "core_strengths": [
                "彻底砍掉 Live2D、联机与向量库，采用静态像素头像 + 3 轮结构化记忆，4 天白盒里程碑完全可交付。",
                "明确单台 DGX Spark 本地 vLLM + Qwen 强制 json_schema 输出及规则回退兜底，工程稳定性高。",
            ],
            "critical_risks": [
                {
                    "risk_id": "F-01",
                    "title": "规则兜底模板需与 LLM 输出共用同一状态 Schema，防止分支割裂",
                    "severity": "medium",
                    "analysis": "若回退规则模板的数据字段与 LLM 输出不一致，测试期容易隐藏前端渲染 Bug。",
                    "citations": [
                        {"section_id": "SEC-03", "quote": "单回合延迟控制在 3 秒以内，解析失败自动回退规则模板"},
                    ],
                },
            ],
            "suggested_cuts": [
                "白盒期暂不接入用户自定义 40 字附言的复杂敏感词过滤，先用基础长度与正则校验",
            ],
            "key_assumptions_to_test": [
                "vLLM (Qwen) 在 3 秒超时阈值内开启 json_schema 的实际 P95 延迟",
            ],
        },
    }

    final_report: Dict[str, Any] = {
        "verdict": "go_with_prototype",
        "priority_recommendation": "改稿收敛极其彻底，v1 全部 3 项 Blocker 风险已正面消除！当前方案边界清晰、验收指标可量化，建议立即启动 4 天白盒原型开发。",
        "recommended_candidate": None,
        "candidate_rankings": [],
        "v1_cut_list": [
            "白盒期暂不加入随机事件扰动，保证因果归因 100% 干净",
            "暂不做第 3 位租客扩展，待第 4 天试玩验收通过后再排期",
        ],
        "v1_cut_details": [
            {
                "feature": "租客随机心情/随机突发事件",
                "reason": "会干扰试玩者判断次日变化究竟来自 AI 记忆还是随机数。",
                "revisit_condition": "首轮 5 人试玩验证因果清晰后再作为趣味变数加入。",
            },
        ],
        "open_risks": [
            {
                "risk_id": "R-05",
                "title": "3 天周期内第 2~3 晚冲突需承接前日记忆，避免模板重复感",
                "severity": "medium",
                "analysis": "需要为第 2 晚准备基于前夜结局派生的 2 个递进冲突节点，防止试玩感到单调。",
                "citations": [
                    {"section_id": "SEC-02", "quote": "两位租客因使用公共客厅爆发具体矛盾（炼金炸炉噪音 vs 午夜冥想）"},
                ],
            },
            {
                "risk_id": "R-06",
                "title": "规则回退模板与 LLM JSON Schema 需共享统一契约",
                "severity": "medium",
                "analysis": "确保推理超时降级时前端因果追踪卡片依然完整渲染。",
                "citations": [
                    {"section_id": "SEC-03", "quote": "解析失败自动回退规则模板"},
                ],
            },
        ],
        "disagreements": [
            {
                "topic": "第 2 晚事件生成方式：完全由 LLM 自由续写 vs. 预设递进冲突槽位",
                "gameplay_stance": "玩法视角希望第 2 晚能根据玩家昨晚的 40 字调停附言动态演化出新矛盾。",
                "feasibility_stance": "可行性视角建议第 2 晚仍用预设冲突骨架，只让 LLM 填充租客态度与具体行动参数，避免 4 天内失控。",
                "recommended_resolution": "裁判折中：第 2 晚使用 2 套预设递进冲突骨架（如“拖欠房租抗议”或“联手抱怨房东偏心”），由前夜状态决定触发哪一套，LLM 仅负责在骨架内生成个性化记忆回应与行动选择。",
            },
        ],
        "prototype_task": {
            "title": "《魔法合租屋》v2 白盒原型冲刺（4 天交付可试玩切片）",
            "target_hypothesis": "验证两位对立租客在 3 天周期内，因房东调停写入的轻量记忆能稳定驱动可观测的次日行为差异。",
            "estimated_days": 4,
            "scope_in": [
                "实现莱恩 vs 薇拉 2 位租客的 3 天周期核心状态机与 3 选 1 + 40 字附言调停界面",
                "接入 DGX Spark vLLM (Qwen) json_schema 推理 + 同构规则回退兜底",
                "上线结算页顶部「因果追踪卡片」，直观展示昨晚干预 → 记忆条目 → 次日行为/租金变动",
                "内置 2 组可复现测试脚本，一键对比「错峰」与「偏袒」两条因果分支",
            ],
            "scope_out": [
                "不扩展第 3 位租客，不制作任何动态立绘与背景音乐",
                "不引入随机事件与外围经济养成",
            ],
            "acceptance_criteria": [
                "5 名试玩者在无口头引导下 90 秒内完成第 1 晚调停并读懂次日因果追踪卡片",
                "至少 4/5 试玩者能准确复述昨夜干预与今日行为变动之间的对应关系",
                "连续执行 20 局不同干预策略，次日行为分支 100% 产生可复现差异且 JSON 零报错",
                "单回合 LLM 推理 P95 耗时 <= 3.0 秒，断网/超时时规则兜底无缝接管",
            ],
        },
    }

    re_review_diff: Dict[str, Any] = {
        "summary": "改稿复评通过！v1 的 4 项遗留风险中，3 项致命 Blocker 已完全解决（Resolved），1 项高危体验项已彻底消除（仅余 2 项中危实现细节待白盒期关注），当前方案已满足进入 4 天最小原型开发的全部条件。",
        "tracked_risks": [
            {
                "risk_id": "R-01",
                "original_title": "资产与联机范围爆炸：12 角色 Live2D + 8 场景 + 联机互访击穿 2 人 14 天工期",
                "original_severity": "blocker",
                "status": "resolved",
                "evidence_from_new_version": "新版明确砍掉了 12 位角色群像、Live2D 立绘、8 场景全景与好友联机互访，收敛为 2 位租客 + 1 公共客厅 + 静态像素头像白盒方案。",
                "citations": [
                    {"section_id": "SEC-01", "quote": "砍掉 12 位角色群像、全天候自由闲聊、家具装修、草药种植、黑市拍卖、Live2D 立绘以及好友联机互访"},
                    {"section_id": "SEC-04", "quote": "使用免费静态像素头像与简洁文字卡片跑通 3 天周期白盒原型"},
                ],
            },
            {
                "risk_id": "R-02",
                "original_title": "AI 记忆因果黑盒：自由无限闲聊无法让玩家清晰感知 NPC 决策改变了经营结果",
                "original_severity": "blocker",
                "status": "resolved",
                "evidence_from_new_version": "新版取消无限闲聊，收敛为 3 个互斥方案 + 40 字理由，并专门设计了次日结算顶部的「因果追踪卡片」及 4/5 试玩者复述验收指标。",
                "citations": [
                    {"section_id": "SEC-03", "quote": "在次日结算面板顶部新增「因果追踪卡片」，明确对照展示“昨夜房东干预 → 租客记忆写入 → 今日具体行为与租金变动”"},
                    {"section_id": "SEC-04", "quote": "至少 4/5 试玩者能准确复述“因为昨晚我偏袒/错峰安排了 X，所以今天租客做出了 Y 行为”"},
                ],
            },
            {
                "risk_id": "R-03",
                "original_title": "多 Agent 后台自由对话引发推理延迟爆炸与状态幻觉",
                "original_severity": "blocker",
                "status": "resolved",
                "evidence_from_new_version": "新版放弃向量库与 12 角色自由对话，改用最近 3 轮轻量结构化记忆 + DGX Spark vLLM 强制 json_schema 输出及 3 秒超时规则回退。",
                "citations": [
                    {"section_id": "SEC-03", "quote": "放弃向量库与自由无限闲聊，改为轻量结构化记忆条目（最近 3 轮事件摘要）"},
                    {"section_id": "SEC-03", "quote": "强制 json_schema 输出，单回合延迟控制在 3 秒以内，解析失败自动回退规则模板"},
                ],
            },
            {
                "risk_id": "R-04",
                "original_title": "6 大外围经营系统并存导致前 3 分钟上手门槛过高",
                "original_severity": "high",
                "status": "partially_addressed",
                "evidence_from_new_version": "已砍除草药、装修、拍卖行与探索等全部外围系统并设定 90 秒上手指标；但 3 天周期中第 2~3 晚的冲突递进节奏尚未写明，需在白盒期补齐防重复机制。",
                "citations": [
                    {"section_id": "SEC-02", "quote": "每天收敛为 3 个固定阶段：1. 夜间冲突触发 2. 房东关键干预 3. 次日可观测结算"},
                ],
            },
        ],
        "newly_introduced_risks": [
            {
                "risk_id": "R-NEW-01",
                "title": "规则回退模板与 LLM 输出 Schema 需保持字段同构",
                "severity": "medium",
                "analysis": "新版新增了“解析失败自动回退规则模板”策略，若回退结构与 LLM 字段不统一，易造成因果卡片字段缺失。",
                "citations": [
                    {"section_id": "SEC-03", "quote": "解析失败自动回退规则模板"},
                ],
            },
        ],
        "ready_for_prototype": True,
    }

    citation_stats = validate_and_ground_outputs([v2], raw_roles, final_report, re_review_diff)

    run_v2 = ReviewRun.objects.create(
        project=project,
        previous_run=run_v1,
        eval_tag="multi_model",
        gameplay_model=gp,
        feasibility_model=fb,
        synthesizer_model=syn,
        status="completed",
        raw_role_outputs=raw_roles,
        final_report=final_report,
        re_review_diff=re_review_diff,
        citation_stats=citation_stats,
        latency_ms=3180,
        progress_log=[
            {"event": "anchoring_done", "section_count": len(sections), "message": f"已完成 v2 切块，生成 {len(sections)} 个 [SEC] 锚点"},
            {"event": "role_completed", "role": "gameplay", "score": 8, "risk_count": 1},
            {"event": "role_completed", "role": "feasibility", "score": 9, "risk_count": 1},
            {"event": "diffing_started", "previous_run_id": run_v1.id},
            {"event": "completed", "verdict": "go_with_prototype", "has_diff": True, "latency_ms": 3180},
        ],
    )
    run_v2.proposal_versions.add(v2)
    return project, v2, run_v2


def _create_compare_three_ideas() -> Tuple[Project, ReviewRun]:
    existing_proj = Project.objects.filter(demo_slug="compare-three-ideas").first()
    if existing_proj:
        run = existing_proj.review_runs.filter(status="completed").first()
        if run:
            return existing_proj, run

    ensure_default_profiles()
    gp = resolve_profile_for_role("gameplay")
    fb = resolve_profile_for_role("feasibility")
    syn = resolve_profile_for_role("synthesizer")

    project = Project.objects.create(
        title="备赛三候选立项 PK：魔法合租屋 vs 怪谈便利店 vs 记忆小镇",
        mode="compare",
        team_size=2,
        dev_days=14,
        target_platform="Web / PC",
        extra_constraints="需在 14 天内交付可公开试玩的 AI 原生游戏，无专职美术，单卡本地可部署",
        demo_slug="compare-three-ideas",
    )

    candidates = [
        ("魔法合租屋（收敛版）", MAGIC_SHAREHOUSE_V2_TEXT),
        ("怪谈便利店", HORROR_STORE_TEXT),
        ("记忆小镇", MEMORY_TOWN_TEXT),
    ]
    versions = []
    for name, text in candidates:
        itype, secs = anchor_document(text, "gdd")
        pv = ProposalVersion.objects.create(
            project=project,
            candidate_name=name,
            version_number=1,
            input_type=itype,
            raw_content=text,
            anchored_sections=secs,
        )
        versions.append(pv)

    raw_roles: Dict[str, Any] = {
        "gameplay": {
            "role": "gameplay",
            "score": 8,
            "core_strengths": [
                "《魔法合租屋（收敛版）》将 AI 记忆直接绑定到次日经营变化，是三个候选中唯一让玩家直观看到 AI 因果闭环的方案。",
                "《怪谈便利店》的 30 秒辨伪规则具备天然紧张感，首局上手门槛极低，适合短视频传播。",
            ],
            "critical_risks": [
                {
                    "risk_id": "G-01",
                    "title": "《怪谈便利店》的 AI 盘问极易出现逻辑自相矛盾，破坏规则推理公平性",
                    "severity": "high",
                    "analysis": "规则怪谈依赖严密线索链，大模型临场自由编造破绽容易前后打架，导致玩家错判产生挫败感。",
                    "citations": [
                        {"section_id": "SEC-01", "quote": "玩家在 30 秒内通过 3 轮 AI 动态盘问决定", "candidate_name": "怪谈便利店"},
                    ],
                },
                {
                    "risk_id": "G-02",
                    "title": "《记忆小镇》缺乏清晰单局循环与即时胜负反馈",
                    "severity": "blocker",
                    "analysis": "10 地标自由漫游 + 50 遗物收集在 14 天内只能做出空壳地图，玩家前 3 分钟找不到驱动目标。",
                    "citations": [
                        {"section_id": "SEC-02", "quote": "玩家可在小镇地图自由漫游、收集 50 件记忆遗物", "candidate_name": "记忆小镇"},
                    ],
                },
            ],
            "suggested_cuts": [
                "直接放弃《记忆小镇》的开放漫游方案，集中火力推进《魔法合租屋（收敛版）》",
                "若将来重启《怪谈便利店》，需将 40 位顾客砍至 6 位，并用结构化破绽池约束 LLM 台词",
            ],
            "key_assumptions_to_test": [
                "《魔法合租屋》2 位租客的夜间冲突调停在 3 天周期内能否持续提供足够策略感",
            ],
        },
        "feasibility": {
            "role": "feasibility",
            "score": 8,
            "core_strengths": [
                "《魔法合租屋（收敛版）》已将资产降级为静态头像 + 单客厅，是三个候选中唯一在 2 人 14 天内具备 90% 以上交付确定性的方案。",
            ],
            "critical_risks": [
                {
                    "risk_id": "F-01",
                    "title": "《怪谈便利店》40 位双形态顾客 + 恐怖音效/Jumpscare 严重超载无美术团队",
                    "severity": "blocker",
                    "analysis": "AI 批量生图 80 张保持风格一致并精准体现“细微怪谈破绽”的修图与对齐成本远超预期。",
                    "citations": [
                        {"section_id": "SEC-03", "quote": "拟靠 AI 批量生图制作 40 位顾客正常/异变双形态立绘", "candidate_name": "怪谈便利店"},
                    ],
                },
                {
                    "risk_id": "F-02",
                    "title": "《记忆小镇》跨 15 NPC 记忆一致性与解谜副本工程量直接爆表",
                    "severity": "blocker",
                    "analysis": "10 地标 + 15 NPC 跨角色记忆校验在 14 天内不可能调通，极高概率烂尾。",
                    "citations": [
                        {"section_id": "SEC-03", "quote": "需大量世界观文案、地图探索交互、解谜关卡设计与跨 NPC 记忆一致性校验", "candidate_name": "记忆小镇"},
                    ],
                },
            ],
            "suggested_cuts": [
                "锁定《魔法合租屋（收敛版）》为唯一主攻方向，另两个候选归档留作赛后备选",
            ],
            "key_assumptions_to_test": [
                "单台 DGX Spark 部署《魔法合租屋》Web + vLLM 并发 10 试玩用户的响应延迟",
            ],
        },
    }

    final_report: Dict[str, Any] = {
        "verdict": "go_with_prototype",
        "priority_recommendation": "在 2 人 / 14 天 / 无专职美术的硬约束下，强烈推荐优先立项 #1「魔法合租屋（收敛版）」：其 AI 记忆因果闭环最契合 AI 原生定位，且 4 天白盒切片交付确定性最高；《怪谈便利店》列为备选（需大幅砍掉 40 顾客资产），《记忆小镇》建议直接放弃。",
        "recommended_candidate": "魔法合租屋（收敛版）",
        "candidate_rankings": [
            {
                "rank": 1,
                "candidate_name": "魔法合租屋（收敛版）",
                "gameplay_score": 8,
                "feasibility_score": 9,
                "verdict": "go_with_prototype",
                "one_line_summary": "AI 记忆直接驱动次日经营结果，范围已收敛至 2 租客 1 冲突，4 天即可跑通可验收白盒。",
                "top_advantage": "玩法差异化与工程交付确定性双高，自带显性因果追踪面板",
                "fatal_risk": "第 2~3 晚需设计递进冲突防重复，否则长局耐玩度不足",
            },
            {
                "rank": 2,
                "candidate_name": "怪谈便利店",
                "gameplay_score": 7,
                "feasibility_score": 4,
                "verdict": "cut_scope_first",
                "one_line_summary": "30 秒辨伪核心钩子强，但 40 位双形态顾客美术与 AI 推理逻辑严谨度风险过高。",
                "top_advantage": "前 30 秒极易上手且极具直播/短视频传播潜力",
                "fatal_risk": "40 顾客双形态资产爆炸 + LLM 临场造破绽易逻辑矛盾",
            },
            {
                "rank": 3,
                "candidate_name": "记忆小镇",
                "gameplay_score": 5,
                "feasibility_score": 2,
                "verdict": "pivot_or_drop",
                "one_line_summary": "开放地标漫游 + 15 NPC 跨记忆解谜体量严重超载，尚无清晰单局循环，14 天内几无交付可能。",
                "top_advantage": "悬疑叙事氛围好，适合长周期叙事团队",
                "fatal_risk": "缺少可验证的最小单局循环，文案与状态同步黑洞",
            },
        ],
        "v1_cut_list": [
            "暂缓《怪谈便利店》与《记忆小镇》，集中 100% 精力攻克《魔法合租屋（收敛版）》",
            "《魔法合租屋》首版严禁回流装修/群像/联机需求，锁定 2 租客 3 天周期闭环",
        ],
        "v1_cut_details": [
            {
                "feature": "并行推进多个题材原型",
                "reason": "2 人团队 14 天并行做两个原型必然两头落空，必须单点打穿。",
                "revisit_condition": "《魔法合租屋》第 4 天原型若未能通过因果感知验收，再切换至砍版《怪谈便利店》。",
            },
        ],
        "open_risks": [
            {
                "risk_id": "R-01",
                "title": "备选《怪谈便利店》40 顾客双形态 AI 生图一致性与推理逻辑穿帮风险",
                "severity": "blocker",
                "analysis": "若中途切题至《怪谈便利店》，必须先将顾客砍到 6 人并锁死结构化破绽槽位。",
                "citations": [
                    {"section_id": "SEC-03", "quote": "拟靠 AI 批量生图制作 40 位顾客正常/异变双形态立绘", "candidate_name": "怪谈便利店"},
                ],
            },
            {
                "risk_id": "R-02",
                "title": "备选《记忆小镇》无单局循环且跨 15 NPC 状态同步必然延期",
                "severity": "blocker",
                "analysis": "典型宏大叙事陷阱，在 14 天工期内无法收敛成可玩原型。",
                "citations": [
                    {"section_id": "SEC-02", "quote": "玩家可在小镇地图自由漫游、收集 50 件记忆遗物", "candidate_name": "记忆小镇"},
                ],
            },
            {
                "risk_id": "R-03",
                "title": "胜出方案《魔法合租屋》需防范第 2~3 晚冲突重复感",
                "severity": "medium",
                "analysis": "首晚冲突清晰，但需为第 2 晚配置承接前夜记忆的递进事件。",
                "citations": [
                    {"section_id": "SEC-02", "quote": "两位租客因使用公共客厅爆发具体矛盾（炼金炸炉噪音 vs 午夜冥想）", "candidate_name": "魔法合租屋（收敛版）"},
                ],
            },
        ],
        "disagreements": [
            {
                "topic": "首选立项排序：《魔法合租屋》 vs 《怪谈便利店》",
                "gameplay_stance": "玩法视角认为《怪谈便利店》在“前 30 秒强钩子与直播传播效果”上略占优势，如果能把顾客砍到 6 位同样很抓人。",
                "feasibility_stance": "可行性视角坚持《魔法合租屋（收敛版）》优势压倒性：无美术团队做恐怖氛围与视觉破绽对齐极易翻车，而合租屋纯文本+卡片即可跑出完整 AI 记忆深度。",
                "recommended_resolution": "裁判裁决：正式立项《魔法合租屋（收敛版）》，设定第 4 天为硬止损点——若 5 人试玩因果复述率低于 60%，再启动砍版《怪谈便利店（6 顾客纯文本守则版）》作为 B 计划。",
            },
        ],
        "prototype_task": {
            "title": "胜出方案《魔法合租屋》4 天最小可玩原型（含第 4 天止损验收）",
            "target_hypothesis": "验证玩家调停 2 位租客夜间冲突后，AI 记忆真实驱动次日经营变动且被试玩者准确感知。",
            "estimated_days": 4,
            "scope_in": [
                "2 位租客（莱恩 vs 薇拉）+ 1 客厅 + 3 天循环状态机",
                "3 选 1 互斥调停策略 + 40 字以内理由输入",
                "vLLM + Qwen json_schema 推理 + 次日「因果追踪卡片」",
            ],
            "scope_out": [
                "冻结《怪谈便利店》与《记忆小镇》全部开发投入",
                "不做其余租客、动态立绘、联机与外围养成",
            ],
            "acceptance_criteria": [
                "5 名外部试玩者在 90 秒内无需口头教学完成第 1 晚调停",
                "至少 4/5 试玩者能准确说出次日租客行动变化的因果来源",
                "20 次自动化对局测试中，不同调停策略 100% 产生可复现的次日行为差异且 JSON 零异常",
            ],
        },
    }

    citation_stats = validate_and_ground_outputs(versions, raw_roles, final_report)

    run = ReviewRun.objects.create(
        project=project,
        eval_tag="multi_model",
        gameplay_model=gp,
        feasibility_model=fb,
        synthesizer_model=syn,
        status="completed",
        raw_role_outputs=raw_roles,
        final_report=final_report,
        citation_stats=citation_stats,
        latency_ms=4260,
        progress_log=[
            {"event": "anchoring_done", "section_count": sum(v.section_count for v in versions), "candidate_count": 3},
            {"event": "role_completed", "role": "gameplay", "score": 8, "risk_count": 2},
            {"event": "role_completed", "role": "feasibility", "score": 8, "risk_count": 2},
            {"event": "completed", "verdict": "go_with_prototype", "latency_ms": 4260},
        ],
    )
    run.proposal_versions.add(*versions)
    return project, run


def load_demo_case(case_slug: str) -> Dict[str, Any]:
    """一键载入内置脱敏样例并返回对应跳转 URL 与元数据。"""
    if case_slug == "magic-sharehouse-v1":
        project, _, run = _create_magic_v1()
        return {
            "case_slug": case_slug,
            "project_id": project.id,
            "run_id": run.id,
            "redirect_url": f"/runs/{run.id}/",
        }
    if case_slug == "magic-sharehouse-v2":
        project, _, run = _create_magic_v2()
        return {
            "case_slug": case_slug,
            "project_id": project.id,
            "run_id": run.id,
            "redirect_url": f"/runs/{run.id}/diff/",
        }
    if case_slug == "compare-three-ideas":
        project, run = _create_compare_three_ideas()
        return {
            "case_slug": case_slug,
            "project_id": project.id,
            "run_id": run.id,
            "redirect_url": f"/runs/{run.id}/",
        }
    raise ValueError(f"Unknown demo case slug: {case_slug}")


def ensure_all_demo_cases() -> None:
    """确保所有内置样例均已写入数据库。"""
    for item in DEMO_CATALOG:
        load_demo_case(item["slug"])
