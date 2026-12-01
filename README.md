# GameHelper · AI 原生独立游戏立项评审与最小原型收敛工具

> 🏆 **本仓库是参加「魔搭 ModelScope · AI+∞ 开发者创作大赛」的参赛作品。**
> 在线体验（魔搭创空间，免登录可玩）：<https://www.modelscope.cn/studios/ITWorkerTango/gamehelper>

> **不做“策划案扩写器”，只做收敛、减法与证伪。**  
> 面向独立游戏开发者与小团队，在正式投入编码前解决三个核心问题：**选哪个** · **砍什么** · **怎么验**。

## 核心能力

1. **输入与 `[SEC-XX]` 文档锚定**：支持“一句话创意”与“Markdown/TXT 完整策划案”，自动按章节/段落生成稳定编号 `[SEC-01]`、`[SEC-02]`，供后续模型精准引用溯源。
2. **关键信息澄清（Node 1）**：仅在简短创意或缺失足以翻转结论的硬约束时触发 3~4 个高价值追问，详细策划案可直接跳过。
3. **双视角独立并行评审（Node 2 · LangChain `RunnableParallel`）**：
   - **Reviewer A（核心玩法评审）**：聚焦核心循环、上手门槛、差异化假设与 AI 行为因果可感知度。
   - **Reviewer B（制作可行性评审）**：聚焦工期爆炸点、算力与状态同步风险、美术与内容量黑洞。
   - 支持 **单方案深评** 与 **多候选横向对比（2~3 个候选题材同约束 PK 排序）**。
4. **分歧保留与裁判汇总（Node 3）**：严禁和稀泥，显式保留双模型冲突与各自依据，输出首版删减清单、经后端校验的引用风险雷达与带可量化验收条件的 **最小原型任务单（支持一键复制 Markdown）**。
5. **版本化改稿复评（Node 4 · Version Diff）**：提交改稿 `v2` 后携带 `v1` 风险清单做逐条销项追踪（`Resolved` / `Partially Addressed` / `Still Open` / `New`）。
6. **A/B 评测命令行**：一键对比 `single_model_one_shot`、`single_model_multi_role` 与 `multi_model_parallel` 三组策略并导出 CSV + Markdown 人工盲测表。

## 快速本地启动（uv + Django）

```bash
# 1. 安装锁定依赖
uv sync

# 2. 复制环境变量（不填 Key 也可直接用内置演示引擎与示范案例体验全流程）
cp .env.example .env

# 3. 数据库迁移与载入内置示范案例（《魔法合租屋》v1/v2、三候选对比）
uv run python manage.py migrate
uv run python manage.py loaddata demo_cases

# 4. 启动本地开发服务器（端口 7860）
uv run python manage.py runserver 0.0.0.0:7860
```

打开浏览器访问 `http://localhost:7860`，点击右上角 **「一键体验内置样例」** 即可 3 秒浏览完整评审报告与复评 Diff。

## 配置真实 LLM 推理

- **云端 OpenAI 兼容 API**：在 `.env` 中填入 `DEEPSEEK_API_KEY`、`DASHSCOPE_API_KEY` 或 `OPENAI_API_KEY`，系统将自动切换到真实双视角并行推理。
- **单台 DGX Spark 本地推理（vLLM + Qwen）**：
  详见 [DGX Spark 单卡部署与压测文档](docs/DGX_SPARK_DEPLOYMENT.md)：
  ```bash
  docker compose -f docker-compose.spark.yml up -d --build
  uv run python manage.py benchmark_spark --base-url http://localhost:8000/v1 --model qwen-reviewer --runs 5
  ```
- **模型连通性冒烟测试**：访问 `/models/` 页面可一键对任意云端 API 或本地 vLLM 发起结构化输出冒烟测试，并支持在工作台按角色自定义模型组合。
- **报告导出**：评审报告与改稿复评 Diff 均支持一键导出为标准 Markdown（`/api/reviews/{id}/export.md`、`/api/reviews/{id}/diff.md`），原型验收 Checklist 勾选进度自动持久化。
- **魔搭创空间 Docker 部署**：
  ```bash
  docker build -t gamehelper .
  docker run -p 7860:7860 --env-file .env gamehelper
  ```

## 运行测试与 A/B 质量评测

```bash
# 运行全部单元测试（解析器 / Pipeline / 引用校验器 / API / SSE）
uv run python manage.py test tests

# 运行单模型 vs 多模型 A/B 质量评测并导出盲测表
uv run python manage.py run_ab_eval --cases tests/sample_gdds/
```
