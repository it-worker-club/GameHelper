"""A/B 质量评测与人工盲测导出模块（严格对齐设计文档第 8 节）。"""
import csv
import json
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from apps.llm_registry.client import resolve_profile_for_role
from apps.proposals.models import Project, ProposalVersion
from apps.proposals.parser import anchor_document

from .pipeline import (
    build_context_payload,
    run_one_shot_eval,
    run_parallel_review,
    run_synthesis,
)
from .validator import validate_and_ground_outputs


@dataclass
class EvalCaseMetric:
    case_file: str
    strategy: str
    latency_ms: int
    verdict: str
    risk_count: int
    blocker_count: int
    cut_count: int
    disagreement_count: int
    acceptance_criteria_count: int
    citation_total: int
    section_accuracy_pct: float
    quote_accuracy_pct: float
    prototype_days: int


def _evaluate_strategy(
    strategy: str,
    project: Project,
    version: ProposalVersion,
) -> tuple[EvalCaseMetric, Dict[str, Any]]:
    ctx = build_context_payload(project, [version])
    gp_profile = resolve_profile_for_role("gameplay")
    fb_profile = resolve_profile_for_role("feasibility")
    syn_profile = resolve_profile_for_role("synthesizer")

    t0 = time.perf_counter()
    raw_roles: Dict[str, Any] = {}

    if strategy == "single_model_one_shot":
        report = run_one_shot_eval(gp_profile, ctx)
    elif strategy == "single_model_multi_role":
        # Single model plays gameplay, feasibility, and synthesizer sequentially (DGX Spark low-VRAM mode)
        g_res, f_res = run_parallel_review(gp_profile, gp_profile, ctx, run_id=None)
        raw_roles = {"gameplay": g_res.model_dump(), "feasibility": f_res.model_dump()}
        report = run_synthesis(gp_profile, ctx, g_res, f_res, run_id=None)
    elif strategy == "multi_model_parallel":
        # Heterogeneous dual models in parallel + synthesizer
        g_res, f_res = run_parallel_review(gp_profile, fb_profile, ctx, run_id=None)
        raw_roles = {"gameplay": g_res.model_dump(), "feasibility": f_res.model_dump()}
        report = run_synthesis(syn_profile, ctx, g_res, f_res, run_id=None)
    else:
        raise ValueError(f"Unknown strategy: {strategy}")

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    report_dict = report.model_dump()
    stats = validate_and_ground_outputs([version], raw_roles, report_dict)

    open_risks = report_dict.get("open_risks", [])
    blockers = [r for r in open_risks if r.get("severity") == "blocker"]
    proto = report_dict.get("prototype_task", {})

    metric = EvalCaseMetric(
        case_file=version.candidate_name,
        strategy=strategy,
        latency_ms=elapsed_ms,
        verdict=report_dict.get("verdict", ""),
        risk_count=len(open_risks),
        blocker_count=len(blockers),
        cut_count=len(report_dict.get("v1_cut_list", [])),
        disagreement_count=len(report_dict.get("disagreements", [])),
        acceptance_criteria_count=len(proto.get("acceptance_criteria", [])),
        citation_total=stats.get("total", 0),
        section_accuracy_pct=stats.get("section_accuracy", 100.0),
        quote_accuracy_pct=stats.get("quote_accuracy", 100.0),
        prototype_days=int(proto.get("estimated_days", 0)),
    )
    return metric, report_dict


def run_ab_evaluation(
    cases_dir: Path,
    output_dir: Optional[Path] = None,
    strategies: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """扫描样本文档目录，运行三组对照实验并导出 CSV 与 Markdown 人工盲测表。"""
    strategies = strategies or [
        "single_model_one_shot",
        "single_model_multi_role",
        "multi_model_parallel",
    ]
    output_dir = output_dir or Path("eval_outputs")
    output_dir.mkdir(parents=True, exist_ok=True)

    case_files = sorted(
        p for p in Path(cases_dir).glob("*") if p.is_file() and p.suffix.lower() in (".md", ".txt")
    )
    if not case_files:
        raise FileNotFoundError(f"No .md or .txt sample GDD files found in {cases_dir}")

    metrics: List[EvalCaseMetric] = []
    blind_records: List[Dict[str, Any]] = []

    for fpath in case_files:
        raw_text = fpath.read_text(encoding="utf-8")
        input_type, anchored = anchor_document(raw_text)

        # In-memory unsaved model instances so eval does not pollute user DB
        project = Project(
            title=f"[Eval] {fpath.stem}",
            mode="single",
            team_size=2,
            dev_days=14,
            target_platform="Web / PC",
            extra_constraints="无专职美术；单卡本地推理或轻量云端 API",
        )
        version = ProposalVersion(
            project=project,
            candidate_name=fpath.name,
            version_number=1,
            input_type=input_type,
            raw_content=raw_text,
            anchored_sections=anchored,
        )

        for strat in strategies:
            metric, report_dict = _evaluate_strategy(strat, project, version)
            metrics.append(metric)
            blind_records.append(
                {
                    "case_file": fpath.name,
                    "strategy": strat,
                    "metric": asdict(metric),
                    "report": report_dict,
                }
            )

    csv_path = output_dir / "ab_eval_metrics.csv"
    with csv_path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=list(asdict(metrics[0]).keys()))
        writer.writeheader()
        for m in metrics:
            writer.writerow(asdict(m))

    md_path = output_dir / "ab_eval_report.md"
    lines = [
        "# GameHelper A/B 质量评测与人工盲测报告",
        "",
        "## 1. 自动化客观指标汇总",
        "",
        "| 样例文件 | 策略组 | 耗时(ms) | 结论 | 风险数 | Blocker数 | 删减数 | 分歧数 | 验收条数 | 引用段落准确率 | 原文摘录匹配率 |",
        "| :--- | :--- | ---: | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for m in metrics:
        lines.append(
            f"| `{m.case_file}` | `{m.strategy}` | {m.latency_ms} | `{m.verdict}` | "
            f"{m.risk_count} | {m.blocker_count} | {m.cut_count} | {m.disagreement_count} | "
            f"{m.acceptance_criteria_count} | {m.section_accuracy_pct}% | {m.quote_accuracy_pct}% |"
        )

    lines.extend(
        [
            "",
            "## 2. 人工盲测评分模板（1~5 分）",
            "",
            "| 样例文件 | 策略组 | 风险命中率（是否提前踩坑预警） | 引用准确率 | 原型任务可执行度 | 备注 |",
            "| :--- | :--- | :---: | :---: | :---: | :--- |",
        ]
    )
    for m in metrics:
        lines.append(f"| `{m.case_file}` | `{m.strategy}` | [ ] / 5 | [ ] / 5 | [ ] / 5 | |")

    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    json_path = output_dir / "ab_eval_details.json"
    json_path.write_text(json.dumps(blind_records, ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "cases_evaluated": len(case_files),
        "runs_total": len(metrics),
        "csv_path": str(csv_path),
        "md_path": str(md_path),
        "json_path": str(json_path),
        "metrics": [asdict(m) for m in metrics],
    }
