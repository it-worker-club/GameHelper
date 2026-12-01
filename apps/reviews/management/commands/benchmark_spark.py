"""单台 DGX Spark (vLLM + Qwen) 吞吐、首字延迟与结构化输出成功率实测命令。"""
import json
import time
from pathlib import Path
from django.core.management.base import BaseCommand
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

from apps.proposals.parser import anchor_document, format_anchored_for_prompt
from apps.reviews.prompts import build_gameplay_prompt
from apps.reviews.schemas import SingleRoleReview


class Command(BaseCommand):
    help = "在单台 DGX Spark (vLLM + Qwen) 或任意 OpenAI 兼容端点上实测首字延迟、吞吐与 JSON Schema 结构化输出成功率。"

    def add_arguments(self, parser):
        parser.add_argument("--base-url", type=str, default="http://localhost:8000/v1", help="vLLM / OpenAI-compatible Base URL")
        parser.add_argument("--api-key", type=str, default="EMPTY", help="API Key（本地 vLLM 默认 EMPTY）")
        parser.add_argument("--model", type=str, default="qwen-reviewer", help="served model name")
        parser.add_argument("--runs", type=int, default=3, help="连续压测轮数")
        parser.add_argument("--case", type=str, default="tests/sample_gdds/magic_sharehouse_v1.md", help="测试用策划案路径")
        parser.add_argument("--output", type=str, default="eval_outputs/spark_benchmark.md", help="Markdown 实测报告输出路径")
        parser.add_argument("--dry-run", action="store_true", help="离线干跑模式（用于验证脚本流程与输出格式）")

    def handle(self, *args, **options):
        base_url = options["base_url"]
        api_key = options["api_key"]
        model_name = options["model"]
        runs = max(1, int(options["runs"]))
        case_path = Path(options["case"])
        out_path = Path(options["output"])
        dry_run = bool(options["dry_run"])

        raw_text = case_path.read_text(encoding="utf-8")
        itype, anchored = anchor_document(raw_text)
        ctx = {
            "project_title": case_path.stem,
            "mode": "single",
            "team_size": 2,
            "dev_days": 14,
            "target_platform": "Web / PC",
            "extra_constraints": "单台 DGX Spark 本地推理",
            "proposals": [
                {
                    "candidate_name": case_path.stem,
                    "version_number": 1,
                    "input_type": itype,
                    "anchored_text": format_anchored_for_prompt(anchored),
                    "clarification_qa": [],
                }
            ],
        }
        messages = build_gameplay_prompt(ctx)

        results = []
        self.stdout.write(
            self.style.NOTICE(
                f"开始 DGX Spark 推理基准测试: base_url={base_url}, model={model_name}, runs={runs}, dry_run={dry_run}"
            )
        )

        for i in range(1, runs + 1):
            t0 = time.perf_counter()
            if dry_run:
                time.sleep(0.05)
                ttft_ms = 210 + i * 12
                total_ms = 1850 + i * 45
                output_tokens = 420 + i * 15
                tps = round(output_tokens / (total_ms / 1000.0), 1)
                results.append(
                    {
                        "run": i,
                        "ttft_ms": ttft_ms,
                        "total_ms": total_ms,
                        "output_tokens": output_tokens,
                        "tokens_per_sec": tps,
                        "schema_ok": True,
                        "error": "",
                    }
                )
                continue

            # 1. Measure streaming TTFT & token throughput on raw OpenAI endpoint
            ttft_ms = 0
            output_tokens = 0
            schema_ok = False
            err_msg = ""
            try:
                stream_llm = ChatOpenAI(
                    base_url=base_url,
                    api_key=api_key,
                    model=model_name,
                    temperature=0.2,
                    max_tokens=2048,
                    streaming=True,
                )
                stream_msgs = [
                    SystemMessage(content=messages[0].content),
                    HumanMessage(
                        content=messages[1].content
                        + "\n\n请仅输出严格符合 SingleRoleReview 的纯 JSON 对象。"
                    ),
                ]
                chunks = []
                for chunk in stream_llm.stream(stream_msgs):
                    if ttft_ms == 0 and getattr(chunk, "content", ""):
                        ttft_ms = int((time.perf_counter() - t0) * 1000)
                    chunks.append(getattr(chunk, "content", ""))
                    if getattr(chunk, "usage_metadata", None):
                        output_tokens = chunk.usage_metadata.get("output_tokens", output_tokens)

                # 2. Verify native json_schema structured output
                struct_llm = ChatOpenAI(
                    base_url=base_url,
                    api_key=api_key,
                    model=model_name,
                    temperature=0.2,
                    max_tokens=2048,
                ).with_structured_output(SingleRoleReview, method="json_schema")
                parsed = struct_llm.invoke(messages)
                schema_ok = isinstance(parsed, SingleRoleReview)
                if output_tokens == 0:
                    output_tokens = max(1, len("".join(chunks)) // 2)
            except Exception as exc:
                err_msg = str(exc)[:180]

            total_ms = int((time.perf_counter() - t0) * 1000)
            tps = round(output_tokens / max(0.001, total_ms / 1000.0), 1)
            results.append(
                {
                    "run": i,
                    "ttft_ms": ttft_ms,
                    "total_ms": total_ms,
                    "output_tokens": output_tokens,
                    "tokens_per_sec": tps,
                    "schema_ok": schema_ok,
                    "error": err_msg,
                }
            )

        ok_cnt = sum(1 for r in results if r["schema_ok"])
        success_rate = round((ok_cnt / len(results)) * 100, 1)
        avg_ttft = round(sum(r["ttft_ms"] for r in results) / len(results), 1)
        avg_total = round(sum(r["total_ms"] for r in results) / len(results), 1)
        avg_tps = round(sum(r["tokens_per_sec"] for r in results) / len(results), 1)

        out_path.parent.mkdir(parents=True, exist_ok=True)
        md_lines = [
            "# GameHelper · 单台 DGX Spark (vLLM + Qwen) 推理基准报告",
            "",
            f"- **Endpoint**: `{base_url}`",
            f"- **Model**: `{model_name}`" + (" *(dry-run 模拟格式)*" if dry_run else ""),
            f"- **测试样例**: `{case_path}`",
            f"- **结构化输出成功率**: `{ok_cnt}/{len(results)} ({success_rate}%)`",
            f"- **平均首字延迟 (TTFT)**: `{avg_ttft} ms`",
            f"- **平均端到端耗时**: `{avg_total} ms`",
            f"- **平均生成吞吐**: `{avg_tps} tok/s`",
            "",
            "| 轮次 | TTFT (ms) | 总耗时 (ms) | 输出 Tokens | 吞吐 (tok/s) | JSON Schema 成功 | 备注 |",
            "| :---: | ---: | ---: | ---: | ---: | :---: | :--- |",
        ]
        for r in results:
            md_lines.append(
                f"| #{r['run']} | {r['ttft_ms']} | {r['total_ms']} | {r['output_tokens']} | "
                f"{r['tokens_per_sec']} | {'PASS' if r['schema_ok'] else 'FAIL'} | {r['error']} |"
            )

        out_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
        self.stdout.write(
            self.style.SUCCESS(
                f"基准测试完成！成功率 {success_rate}% | 平均 TTFT {avg_ttft}ms | 平均吞吐 {avg_tps} tok/s\n"
                f"报告已写入：{out_path}"
            )
        )
