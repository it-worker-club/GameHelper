from pathlib import Path
from django.core.management.base import BaseCommand
from apps.reviews.eval_runner import run_ab_evaluation


class Command(BaseCommand):
    help = "运行单模型 vs 双视角多模型立项评审 A/B 评测，并导出 CSV 与 Markdown 盲测报告。"

    def add_arguments(self, parser):
        parser.add_argument(
            "--cases",
            type=str,
            default="tests/sample_gdds/",
            help="待评测历史策划案目录（包含 .md 或 .txt 文件）",
        )
        parser.add_argument(
            "--output",
            type=str,
            default="eval_outputs/",
            help="评测结果输出目录",
        )
        parser.add_argument(
            "--strategies",
            nargs="+",
            default=[
                "single_model_one_shot",
                "single_model_multi_role",
                "multi_model_parallel",
            ],
            help="要运行的对照策略列表",
        )

    def handle(self, *args, **options):
        cases_dir = Path(options["cases"])
        output_dir = Path(options["output"])
        strategies = options["strategies"]

        self.stdout.write(self.style.NOTICE(f"开始运行 A/B 评测：cases={cases_dir}, strategies={strategies}"))
        result = run_ab_evaluation(cases_dir=cases_dir, output_dir=output_dir, strategies=strategies)

        self.stdout.write(
            self.style.SUCCESS(
                f"评测完成！共评估 {result['cases_evaluated']} 份策划案，执行 {result['runs_total']} 次评审。\n"
                f"  - CSV 指标表: {result['csv_path']}\n"
                f"  - Markdown 盲测报告: {result['md_path']}\n"
                f"  - 完整 JSON 明细: {result['json_path']}"
            )
        )
