# GameHelper 单台 DGX Spark 本地部署与实测方案

本文档提供 **GameHelper** 在单台 **NVIDIA DGX Spark**（统一内存架构，支持单卡高效运行 14B~32B 参数量级 Qwen 推理模型）上部署核心 AI 推理服务（vLLM）与 Web 应用的一体化方案，满足全链路离线私有化运行与赛事单台 DGX Spark 部署要求。

---

## 1. 部署拓扑

```text
┌──────────────────────────────────────────────────────────────────────┐
│                     单台 NVIDIA DGX Spark 主机                        │
│                                                                      │
│  ┌──────────────────────────────┐   HTTP (OpenAI API / json_schema)  │
│  │  gamehelper-web (Port 7860)  │ ─────────────────────────────────► │
│  │  Django + Gunicorn + SSE     │                                    │
│  │  LangChain RunnableParallel  │ ◄───────────────────────────────── │
│  └──────────────┬───────────────┘                                    │
│                 │                    ┌─────────────────────────────┐ │
│                 ▼                    │  vLLM OpenAI Server (:8000) │ │
│     SQLite / Persistent Volume       │  Qwen2.5-32B-Instruct       │ │
│     (/app/data/db.sqlite3)           │  --enable-auto-tool-choice  │ │
│                                      │  --tool-call-parser hermes  │ │
│                                      └─────────────────────────────┘ │
└──────────────────────────────────────────────────────────────────────┘
```

## 2. 单卡显存与并发策略

在单台 DGX Spark 上推荐两种模型编排模式：

| 模式 | 适用场景 | 推荐模型配置 | 说明 |
| :--- | :--- | :--- | :--- |
| **`single_model_multi_role`（推荐默认）** | 最省显存、高吞吐 | 单实例 `Qwen/Qwen2.5-32B-Instruct`（`--served-model-name qwen-reviewer`） | 玩法评审（`temp=0.25`）、可行性评审（`temp=0.15`）、裁判汇总（`temp=0.20`）共享同一 vLLM 权重，依托 vLLM Continuous Batching 并行处理双视角请求 |
| **`multi_model_parallel`（异构双模型）** | 极致视角差异化 | 本地 vLLM 承担可行性评审 + 云端 DeepSeek/Qwen-Max 承担玩法评审 | 在 `/models/` 页面分别绑定不同 `LLMProfile` 即可零代码切换 |

## 3. 一键启动步骤

```bash
# 1. 准备环境变量（如需从 HuggingFace 拉取私有/受限权重可配置 Token）
export DJANGO_SECRET_KEY="replace-with-random-secret"
export HUGGING_FACE_HUB_TOKEN=""

# 2. 启动 vLLM + GameHelper Web 一体化容器编排
docker compose -f docker-compose.spark.yml up -d --build

# 3. 观察 vLLM 加载模型与健康检查状态
docker compose -f docker-compose.spark.yml logs -f vllm
```

当 `http://<DGX_SPARK_IP>:8000/v1/models` 返回 `qwen-reviewer` 后，访问 `http://<DGX_SPARK_IP>:7860` 即可使用。

> **自动路由机制**：当 `LOCAL_VLLM_BASE_URL=http://vllm:8000/v1` 生效时，`apps/llm_registry/client.py` 会自动注册 `DGX Spark vLLM (Gameplay/Feasibility/Synthesizer/Clarifier)` 四个配置并优先路由到本地推理，无需手动修改代码。

## 4. 连通性与结构化输出压测验证

可在 Web 界面的 `/models/` 页面点击 **「测试连通」** 实时验证单步 JSON Schema 响应，或在容器/宿主机运行内置基准测试命令记录 **首字延迟（TTFT）**、**吞吐（tok/s）** 与 **JSON Schema 成功率**：

```bash
uv run python manage.py benchmark_spark \
  --base-url http://localhost:8000/v1 \
  --model qwen-reviewer \
  --runs 5 \
  --output eval_outputs/spark_benchmark.md
```

同时运行单模型 vs 多角色 A/B 质量评测：

```bash
uv run python manage.py run_ab_eval \
  --cases tests/sample_gdds/ \
  --strategies single_model_one_shot single_model_multi_role
```
