# GameHelper 技术设计与冲刺开发文档 (v1.1)

> **定位**：面向独立游戏开发者与小团队的 AI 原生立项评审与最小原型收敛工具。  
> **技术栈**：Django + uv + LangChain + Tailwind CSS + HTMX + Alpine.js + 魔搭创空间 Docker / DGX Spark (vLLM + Qwen)。

---

## 1. 产品定位与边界

### 1.1 核心目标
在团队正式投入编码前，通过结构化评审解决三个致命问题：
1. **选哪个**：多个候选题材在同一组工期、人力与算力约束下，哪个最值得先做。
2. **砍什么**：首版（MVP）必须删减哪些高风险、低验证价值的功能，防止范围蔓延。
3. **怎么验**：把核心玩法假设压缩成一个带**可量化验收条件**的最小原型任务（例如《魔法合租屋》中“两位租客 + 一次夜间冲突 + 一次房东干预 + 次日行为变化可观测”的最小切片）。

### 1.2 明确不做的事（Non-Goals）
* **不做“策划案扩写器”**：严禁把一句话创意扩写成万字设定集，所有 AI 输出只服务于**收敛、减法与证伪**。
* **不做重型项目管理（Jira 替代）**：只管“立项评审 → 原型验收 → 改稿复评”闭环，不引入甘特图、多人权限审批流。

---

## 2. 系统架构与核心工作流

### 2.1 整体架构

```text
┌─────────────────────────────────────────────────────────────────────────┐
│        前端交互层 (Django Templates + Tailwind CSS + HTMX + Alpine.js)   │
│  [1. 极简工作台]  [2. 追问澄清抽屉]  [3. 分屏报告与引用溯源]  [4. 复评Diff] │
└───────────────────────────────────┬─────────────────────────────────────┘
                                    │ HTTP / SSE (流式阶段进度推送)
┌───────────────────────────────────▼─────────────────────────────────────┐
│                        Django 核心业务层 (Python 3.12 + uv)              │
│  ┌──────────────┐  ┌──────────────────┐  ┌───────────────────────────┐  │
│  │ 文档解析与锚定 │  │ 评审任务编排与队列  │  │ 版本控制与复评 Diff 引擎   │  │
│  │ (Section ID) │  │ (Async/Thread)   │  │ (Risk Tracking)           │  │
│  └──────┬───────┘  └────────┬─────────┘  └─────────────┬─────────────┘  │
│         └───────────────────┼──────────────────────────┘                │
│                             ▼                                           │
│                 ORM 存储层 (SQLite 开发/演示 | PostgreSQL 生产)           │
└───────────────────────────────────┬─────────────────────────────────────┘
                                    │
┌───────────────────────────────────▼─────────────────────────────────────┐
│                      LangChain Agent 编排层                              │
│  [Node 1: 澄清判定] -> [Node 2: 并行独立评审 (玩法模型 || 可行性模型)]       │
│                    -> [Node 3: 分歧保留与裁判汇总] -> [Node 4: 复评比对]   │
└───────────────────────────────────┬─────────────────────────────────────┘
                                    │ OpenAI-Compatible API
              ┌─────────────────────┴─────────────────────┐
              ▼                                           ▼
   ┌─────────────────────┐                    ┌─────────────────────────┐
   │  云端 LLM API       │                    │ 单台 DGX Spark 本地推理  │
   │ (DeepSeek/Qwen/等)  │                    │ (vLLM + Qwen 结构化输出) │
   └─────────────────────┘                    └─────────────────────────┘
```

### 2.2 五段式核心业务流
1. **输入与文档锚定（Ingest & Anchor）**：
   * 支持“一句话创意”或“完整策划案（Markdown/TXT）”输入，并必填硬约束：`团队规模`、`开发期限（天）`、`目标平台`。
   * 详细策划案自动按标题/段落切分为带稳定编号的块（如 `[SEC-01]`、`[SEC-02]`），供后续模型精准引用原文。
2. **关键信息澄清（Clarify）**：
   * 仅对“简短创意”或“缺失足以翻转结论的关键约束”触发，生成 **3~4 个高价值追问**。
   * 详细策划案可直接跳过澄清进入评审，或在缺失核心机制时做轻量补问。
3. **双视角独立并行评审（Independent Parallel Review）**：
   * 后台配置两组模型（或同一本地模型的双角色配置）并行执行：
     * **Reviewer A（核心玩法评审）**：聚焦核心循环、上手门槛、差异化假设、玩家能否感知到 AI 带来的结果变化。
     * **Reviewer B（制作可行性评审）**：聚焦工期爆炸点、技术/算力/状态同步风险、美术与内容量黑洞。
   * **多候选对比模式**：一次提交 2~3 个备选点子时，强制注入同一组约束进行横向打分与排序。
4. **分歧保留与汇总（Synthesize）**：
   * 裁判节点读取两位评审的结构化输出，产出：优先推荐结论、首版删减清单、待验证关键假设、**1 个带可量化验收条件的最小原型任务**，并显式保留两位评审的核心分歧与各自依据。
5. **改稿复评（Versioned Re-review）**：
   * 开发者修改策划案并提交 `v2` 后，系统自动携带 `v1` 的风险清单与原型任务作为上下文，输出逐条状态变更：`已回应 (Resolved)`、`部分缓解 (Partially Addressed)`、`仍未解决 (Still Open)`、`新增风险 (New)`。

---

## 3. 项目目录结构（uv + Django）

```text
gamehelper/
├── pyproject.toml              # uv 依赖与项目配置
├── uv.lock                     # 锁定版本，保证本地与 Docker 复现
├── .env.example                # 环境变量模板
├── Dockerfile                  # 魔搭创空间部署镜像
├── docker-compose.spark.yml    # 单台 DGX Spark (vLLM + Web) 部署编排
├── manage.py
├── config/                     # Django 项目配置
│   ├── settings.py
│   ├── urls.py
│   └── wsgi.py / asgi.py
├── apps/
│   ├── llm_registry/           # 模型配置管理（云端 API / 本地 vLLM）
│   │   ├── models.py
│   │   ├── client.py           # LangChain ChatOpenAI 统一工厂
│   │   └── admin.py
│   ├── proposals/              # 项目、策划案版本、段落锚定与内置样例
│   │   ├── models.py
│   │   ├── parser.py           # Markdown/文本切块与 [SEC-XX] 锚定
│   │   └── fixtures/           # 内置示范案例（魔法合租屋等）
│   ├── reviews/                # 核心评审 Agent、Schema、Prompt 与报告
│   │   ├── models.py
│   │   ├── schemas.py          # Pydantic 结构化输出协议
│   │   ├── prompts.py          # 澄清/玩法/可行性/汇总/复评提示词
│   │   ├── pipeline.py         # LangChain LCEL 并行编排引擎
│   │   └── eval_runner.py      # 单模型 vs 多模型对比评测脚本
│   └── web/                    # API 路由、页面视图与前端模板
│       ├── api.py              # REST / SSE 接口
│       ├── views.py
│       ├── static/web/         # 自定义微动效 CSS、图标资源
│       └── templates/web/      # base.html、workspace.html、report.html、diff.html
└── tests/
    ├── test_parser.py
    ├── test_pipeline.py
    └── sample_gdds/            # 用于盲测验证的历史策划案
```

---

## 4. 核心数据模型设计（Django Models）

```python
# apps/llm_registry/models.py
from django.db import models

class LLMProfile(models.Model):
    """统一的模型配置，兼容云端 OpenAI 协议与本地 DGX Spark vLLM"""
    ROLE_CHOICES = [
        ("clarifier", "澄清助手"),
        ("gameplay", "核心玩法评审"),
        ("feasibility", "制作可行性评审"),
        ("synthesizer", "裁判汇总与复评"),
    ]
    name = models.CharField(max_length=100, unique=True)
    provider = models.CharField(max_length=50, default="openai_compatible")  # cloud / vllm_local
    base_url = models.URLField()
    api_key_env = models.CharField(max_length=100, help_text="环境变量名，避免明文落库")
    model_name = models.CharField(max_length=120)
    temperature = models.FloatField(default=0.2)
    max_tokens = models.IntegerField(default=4096)
    supports_json_schema = models.BooleanField(default=True)
    default_role = models.CharField(max_length=20, choices=ROLE_CHOICES, blank=True)
    is_active = models.BooleanField(default=True)
```

```python
# apps/proposals/models.py
from django.db import models

class Project(models.Model):
    MODE_CHOICES = [("single", "单方案深评"), ("compare", "多候选横向对比")]
    title = models.CharField(max_length=200)
    mode = models.CharField(max_length=20, choices=MODE_CHOICES, default="single")
    team_size = models.PositiveIntegerField(default=2, help_text="团队人数")
    dev_days = models.PositiveIntegerField(default=14, help_text="首版可投入开发天数")
    target_platform = models.CharField(max_length=100, default="Web / PC")
    extra_constraints = models.TextField(blank=True, help_text="如：无专职美术、需单卡本地部署")
    created_at = models.DateTimeField(auto_now_add=True)

class ProposalVersion(models.Model):
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="versions")
    candidate_name = models.CharField(max_length=120, default="主方案")
    version_number = models.PositiveIntegerField(default=1)
    input_type = models.CharField(max_length=20, choices=[("pitch", "一句话创意"), ("gdd", "详细策划案")])
    raw_content = models.TextField()
    anchored_sections = models.JSONField(default=list)  # [{"id": "SEC-01", "heading": "...", "text": "..."}]
    clarification_qa = models.JSONField(default=list)   # [{"q": "...", "a": "..."}]
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["candidate_name", "-version_number"]
```

```python
# apps/reviews/models.py
from django.db import models
from apps.proposals.models import Project, ProposalVersion
from apps.llm_registry.models import LLMProfile

class ReviewRun(models.Model):
    STATUS_CHOICES = [
        ("pending", "排队中"),
        ("clarifying", "待澄清"),
        ("running", "并行评审中"),
        ("synthesizing", "汇总中"),
        ("completed", "已完成"),
        ("failed", "失败"),
    ]
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="review_runs")
    proposal_versions = models.ManyToManyField(ProposalVersion, related_name="review_runs")
    previous_run = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL)

    eval_tag = models.CharField(max_length=50, default="multi_model")
    gameplay_model = models.ForeignKey(LLMProfile, null=True, on_delete=models.SET_NULL, related_name="+")
    feasibility_model = models.ForeignKey(LLMProfile, null=True, on_delete=models.SET_NULL, related_name="+")
    synthesizer_model = models.ForeignKey(LLMProfile, null=True, on_delete=models.SET_NULL, related_name="+")

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending")
    raw_role_outputs = models.JSONField(default=dict)
    final_report = models.JSONField(default=dict)
    re_review_diff = models.JSONField(default=dict)

    latency_ms = models.IntegerField(default=0)
    token_usage = models.JSONField(default=dict)
    error_message = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
```

---

## 5. 核心 AI / Agent 编排与结构化输出协议

### 5.1 Pydantic 结构化输出 Schema

```python
# apps/reviews/schemas.py
from typing import List, Literal
from pydantic import BaseModel, Field

class Citation(BaseModel):
    section_id: str = Field(description="原文段落编号，如 SEC-02；若是一句话创意填 PITCH")
    quote: str = Field(description="从原文中截取的不超过40字的关键原句，禁止编造")

class ClarificationOutput(BaseModel):
    need_clarification: bool
    reason: str
    questions: List[str] = Field(default_factory=list, max_length=4)

class RiskItem(BaseModel):
    risk_id: str = Field(description="短编号，如 R-01，便于复评追踪")
    title: str
    severity: Literal["blocker", "high", "medium"]
    analysis: str
    citations: List[Citation] = Field(default_factory=list)

class SingleRoleReview(BaseModel):
    role: Literal["gameplay", "feasibility"]
    score: int = Field(ge=1, le=10)
    core_strengths: List[str]
    critical_risks: List[RiskItem]
    suggested_cuts: List[str]
    key_assumptions_to_test: List[str]

class DisagreementItem(BaseModel):
    topic: str
    gameplay_stance: str
    feasibility_stance: str
    recommended_resolution: str

class PrototypeTask(BaseModel):
    title: str
    target_hypothesis: str
    estimated_days: int
    scope_in: List[str]
    scope_out: List[str]
    acceptance_criteria: List[str]

class SynthesisReportSchema(BaseModel):
    verdict: Literal["go_with_prototype", "cut_scope_first", "pivot_or_drop"]
    priority_recommendation: str
    v1_cut_list: List[str]
    open_risks: List[RiskItem]
    disagreements: List[DisagreementItem]
    prototype_task: PrototypeTask

class RiskDiffItem(BaseModel):
    risk_id: str
    original_title: str
    status: Literal["resolved", "partially_addressed", "still_open"]
    evidence_from_new_version: str
    citations: List[Citation] = Field(default_factory=list)

class ReReviewDiffSchema(BaseModel):
    summary: str
    tracked_risks: List[RiskDiffItem]
    newly_introduced_risks: List[RiskItem] = Field(default_factory=list)
    ready_for_prototype: bool
```

### 5.2 LangChain 并行编排与结构化容错

```python
# apps/reviews/pipeline.py
import os
from langchain_openai import ChatOpenAI
from langchain_core.runnables import RunnableParallel
from .schemas import SingleRoleReview

def build_llm(profile):
    return ChatOpenAI(
        base_url=profile.base_url,
        api_key=os.environ.get(profile.api_key_env, "EMPTY"),
        model=profile.model_name,
        temperature=profile.temperature,
        max_tokens=profile.max_tokens,
    )

def invoke_structured(llm, prompt_messages, schema, supports_json_schema=True):
    method = "json_schema" if supports_json_schema else "json_mode"
    structured_llm = llm.with_structured_output(schema, method=method)
    return structured_llm.with_retry(stop_after_attempt=2).invoke(prompt_messages)

def run_parallel_review(gameplay_llm, feasibility_llm, context_payload: dict):
    parallel_chain = RunnableParallel(
        gameplay=lambda x: invoke_structured(
            gameplay_llm, build_gameplay_prompt(x), SingleRoleReview
        ),
        feasibility=lambda x: invoke_structured(
            feasibility_llm, build_feasibility_prompt(x), SingleRoleReview
        ),
    )
    return parallel_chain.invoke(context_payload)
```

### 5.3 提示词设计铁律
1. **反讨好原则**：明确角色 KPI 是“帮小团队避开烂尾”，而非鼓励开发者。
2. **强制引用锚定**：所有 `RiskItem` 必须引用 `[SEC-XX]` 与原文摘录；后端校验器落库前核验 `section_id` 合法性，防止幻觉引用。
3. **分歧保留指令**：禁止裁判节点“和稀泥”，玩法与可行性冲突时必须写入 `disagreements` 并给出最小实验裁决方案。
4. **可验收约束**：`acceptance_criteria` 必须描述玩家可观测的行为变化，禁止出现“好玩”“流畅”等不可量化形容词。

---

## 6. 前端视觉设计与美化规范（核心体验）

为了让 GameHelper 在开发者日常使用和公开演示中都具备“专业工具感”而不是“粗糙的表单套壳”，前端采用 **Linear / Vercel 风格的精密深色工作台（Dark Studio UI）**，同时支持一键切换浅色阅读模式。

### 6.1 前端技术选型（冲刺期最高颜值/工时比）
* **Django Templates + Tailwind CSS (CDN 或独立 CLI 构建)**：零前后端分离联调成本，直接享受精细的排版、毛玻璃与暗色主题。
* **HTMX**：负责异步提交、SSE 实时进度流更新、复评局部刷新，页面无白屏闪烁。
* **Alpine.js**：负责轻量级交互状态（点击 `[SEC-02]` 标签平滑滚动并高亮原文、Tab 切换、原型 Checklist 勾选、一键复制 Markdown）。
* **Lucide Icons**：统一线性图标，保持极简工程质感。

### 6.2 视觉设计系统（Design Tokens）

| 视觉维度 | 设计规范（默认深色模式 Dark Studio） | Tailwind 参考类 |
| :--- | :--- | :--- |
| **背景层次** | 主画布深灰黑 + 卡片微亮层 + 悬浮细边框 | `bg-[#0B0D12]` / `bg-[#131722]` / `border-white/10` |
| **主强调色** | 赛博靛蓝（核心操作按钮、激活态、焦点环） | `bg-indigo-500 hover:bg-indigo-400` |
| **状态语义色** | 🟢 可立项/已解决 (`emerald-400`)<br>🟡 需砍范围/部分缓解 (`amber-400`)<br>🔴 致命风险/Blocker (`rose-500`) | 配合 `bg-*-500/10 border-*-500/30 text-*-300` 制作高级半透明徽章（Badge） |
| **双评审区分色** | 玩法视角（紫色 `violet-400`） vs. 可行性视角（青色 `cyan-400`） | 用于双模型进度条、分歧对比卡片的左右边框标识 |
| **字体排版** | 中文无衬线 + 等宽数字/编号（`[SEC-01]`, `R-01`, `v1 -> v2`） | `font-sans antialiased` + `font-mono tabular-nums` |

### 6.3 四大核心页面的美化与交互细节

#### 1. 工作台首页（Workspace）
* **顶部 Hero 精简区**：单行展示产品定位 + 右侧显眼的 **「一键体验内置样例」下拉胶囊**（如《魔法合租屋》v1 初评 / v2 复评），让新用户 3 秒内看到完整价值，避免面对空白输入框发呆。
* **约束条件可视化条**：将“团队人数 / 开发天数 / 目标平台”做成紧凑的图标化参数条（Pill Bar），而不是占满半屏的传统竖排表单。
* **模式切换器**：顶部 Segmented Control 平滑切换 `单方案深评` 与 `多候选横向对比`。

#### 2. 评审进行中：实时透明的 Agent 流水线动效（SSE）
* 告别枯燥的转圈 Loading，展示一个**可视化的 3 步并行进度看板**：
  * Step 1：文档切块与锚定（已完成，显示切分出 `12` 个 `[SEC]` 锚点）。
  * Step 2：双模型并行卡片（左侧紫色 `玩法评审` 与右侧青色 `可行性评审` 各自带脉冲呼吸灯，谁先跑完谁先亮起绿勾并预览评分）。
  * Step 3：裁判汇总与原型生成。

#### 3. 评审报告页（核心高光页面：双栏联动布局）
* **顶部决策横幅（Verdict Banner）**：
  * 醒目的状态大徽章（`GO WITH PROTOTYPE` / `CUT SCOPE FIRST` / `PIVOT`）+ 一句话核心建议 + 耗时/模型组合元数据标签。
* **左侧 65%（结构化报告主区）**：
  * **Tab 1：核心结论与删减清单**：删减项自带“删除线动效预览”和删减理由。
  * **Tab 2：风险雷达（Risk Cards）**：按 `Blocker > High > Medium` 排序，每条风险底部附带可点击的 `[SEC-04]` 引用胶囊。
  * **Tab 3：专家分歧擂台（Disagreement Split Card）**：左右分栏对比紫色（玩法）与青色（可行性）的冲突观点，底部给出裁判折中建议，视觉上极有辨识度。
  * **置顶/底部高亮卡片：最小原型任务单（Prototype Ticket）**：仿 GitHub Issue / Linear Ticket 风格，带**可交互勾选的验收条件 Checklist**，右上角提供 **「复制为 Markdown 任务单」** 按钮（点击后 Toast 提示已复制）。
* **右侧 35%（固定悬浮：原文溯源抽屉 / 侧边栏）**：
  * 展示带 `[SEC-01]` 编号的策划案原文。
  * **联动高亮交互**：当用户在左侧点击任意风险卡片里的 `[SEC-04]` 标签时，右侧原文自动平滑滚动到 `SEC-04`，并触发持续 2 秒的琥珀色边框闪烁高亮（`ring-2 ring-amber-400/80`），实现“所见即所证”。

#### 4. 改稿复评对比页（Version Diff）
* **顶部风险销项进度条**：直观展示 `已解决 3 / 部分缓解 1 / 仍未解决 1` 的彩色分段进度条。
* **状态流转卡片**：每条旧风险左侧显示 `v1 原始描述`，中间用箭头连接状态徽章（如 `R-01: Blocker → Resolved`），右侧展示 `v2` 中对应的修改依据与原文引用。

---

## 7. 核心 API 端点

| 方法 | 路径 | 职责 |
| :--- | :--- | :--- |
| `POST` | `/api/projects/` | 创建项目（含团队人数、工期、平台、单方案/多候选模式） |
| `POST` | `/api/projects/{id}/versions/` | 提交初稿或新版本（自动执行 `parser.py` 段落锚定） |
| `POST` | `/api/versions/{id}/clarify/` | 检查是否需要追问并返回问题列表 |
| `POST` | `/api/projects/{id}/reviews/` | 触发评审任务（支持指定 `previous_run_id` 进入复评模式） |
| `GET` | `/api/reviews/{run_id}/stream/` | SSE 推送评审阶段状态（玩法评审完成 → 可行性完成 → 汇总完成） |
| `GET` | `/api/reviews/{run_id}/` | 获取完整结构化报告、引用锚点与复评 Diff |
| `POST` | `/api/demo/load/{case_slug}/` | 一键载入内置脱敏样例（如《魔法合租屋》v1 → v2 复评演示） |

---

## 8. 质量评测与 A/B 验证模块

为了客观验证“双模型并行”对比“单模型”的实际收益，内置轻量 CLI 评测命令：

```bash
uv run python manage.py run_ab_eval --cases tests/sample_gdds/
```

* **对照组**：
  1. `single_model_one_shot`：单模型一次性输出完整报告。
  2. `single_model_multi_role`：单模型串行扮演玩法/可行性/裁判三角色（单卡 DGX Spark 最省显存方案）。
  3. `multi_model_parallel`：双异构模型并行评审 + 裁判汇总。
* **人工盲测维度（导出 CSV/Markdown）**：
  * **风险命中率**：是否提前发现了实际开发中踩过的坑。
  * **引用准确率**：`[SEC-XX]` 与原文摘录是否 100% 匹配。
  * **任务可执行度**：给出的原型任务是否能直接转成开发和试玩任务。

---

## 9. 部署方案

### 9.1 魔搭创空间 Docker 部署（公开体验版）

```dockerfile
FROM python:3.12-slim

WORKDIR /app
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

COPY . .
RUN uv run python manage.py collectstatic --noinput

EXPOSE 7860
CMD ["sh", "-c", "uv run python manage.py migrate && uv run python manage.py loaddata demo_cases || true && uv run gunicorn config.wsgi:application --bind 0.0.0.0:7860 --workers 2 --threads 4 --timeout 180"]
```

### 9.2 单台 DGX Spark 本地部署方案（vLLM + Web 一体化）

```yaml
services:
  vllm:
    image: vllm/vllm-openai:latest
    runtime: nvidia
    ports:
      - "8000:8000"
    volumes:
      - ~/.cache/huggingface:/root/.cache/huggingface
    command: >
      --model Qwen/Qwen2.5-32B-Instruct
      --served-model-name qwen-reviewer
      --max-model-len 16384
      --enable-auto-tool-choice
      --tool-call-parser hermes
      --gpu-memory-utilization 0.85

  gamehelper-web:
    build: .
    ports:
      - "7860:7860"
    depends_on:
      - vllm
    environment:
      - LOCAL_VLLM_BASE_URL=http://vllm:8000/v1
      - LOCAL_VLLM_API_KEY=EMPTY
      - DJANGO_DEBUG=False
```

---

## 10. 冲刺开发排期（4 阶段 Checklist）

### Phase 1：骨架与结构化输出冒烟（Day 1）
- [ ] `uv init` 初始化项目，锁定 `django`, `langchain`, `langchain-openai`, `pydantic`, `gunicorn`, `whitenoise`。
- [ ] 完成 `LLMProfile`、`Project`、`ProposalVersion`、`ReviewRun` 迁移与 Django Admin 注册。
- [ ] 写完 `parser.py`（Markdown 按标题/段落切块生成 `[SEC-01]` 锚点）。
- [ ] 跑通 `invoke_structured` 在云端 API 和本地 vLLM (Qwen) 上的结构化输出冒烟测试。

### Phase 2：核心五段式 Pipeline 闭环（Day 2）
- [ ] 实现 `Clarify` 节点（简短创意追问生成）。
- [ ] 实现 `RunnableParallel` 双视角并行评审节点（玩法 vs. 可行性）与 Prompt 精调。
- [ ] 实现 `Synthesize` 裁判节点（含删减清单、分歧保留、带验收条件的原型任务）。
- [ ] 加入引用校验器：自动核验输出中的 `section_id` 合法性。

### Phase 3：复评 Diff、多方案对比与样例库（Day 3）
- [ ] 实现 `ReReviewDiff` 节点：携带 `previous_run` 风险清单做逐条状态追踪（Resolved / Open / New）。
- [ ] 实现 `compare` 模式：同一约束下横向对比 2~3 个候选点子并输出排序理由。
- [ ] 制作 2 份内置脱敏示范案例（例如《魔法合租屋》初版 → 改稿复评版），写入 Django Fixture。
- [ ] 跑完 `run_ab_eval` 盲测，用真实旧策划案验证多模型 vs 单模型收益。

### Phase 4：前端美化、动效联调与双环境部署（Day 4）
- [ ] 搭建 `base.html`（Dark Studio 视觉主题 + Tailwind + HTMX + Alpine.js + Lucide Icons）。
- [ ] 完成 4 个核心页面，重点打磨：**SSE 并行进度看板**、**点击 `[SEC-XX]` 右侧原文平滑滚动高亮**、**原型任务单 Markdown 一键复制**与**复评进度条**。
- [ ] 编写 `Dockerfile` 并在本地验证 `7860` 端口启动与一键载入 Demo。
- [ ] 在单台 DGX Spark 上实测 `docker-compose.spark.yml`，记录吞吐、首字延迟与结构化输出成功率。