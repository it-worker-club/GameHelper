import tempfile
from pathlib import Path
from django.core.management import call_command
from django.test import TestCase, override_settings

from apps.llm_registry.client import ensure_default_profiles
from apps.proposals.models import Project, ProposalVersion
from apps.proposals.parser import anchor_document
from apps.reviews.eval_runner import run_ab_evaluation
from apps.reviews.models import ReviewRun
from apps.reviews.pipeline import execute_review_run, run_clarification
from apps.reviews.validator import validate_and_ground_outputs


@override_settings(GAMEHELPER_FORCE_DEMO_SIMULATOR=True)
class PipelineTests(TestCase):
    def setUp(self):
        ensure_default_profiles()

    def test_clarify_triggers_for_pitch_and_skips_for_gdd(self):
        proj = Project.objects.create(title="测试项目", mode="single", team_size=2, dev_days=14)

        pitch_text = "做一个有记忆的魔法合租经营游戏"
        itype, secs = anchor_document(pitch_text)
        pv_pitch = ProposalVersion.objects.create(
            project=proj, candidate_name="测试", version_number=1, input_type=itype, raw_content=pitch_text, anchored_sections=secs
        )
        out_pitch = run_clarification(pv_pitch)
        self.assertTrue(out_pitch.need_clarification)
        self.assertGreaterEqual(len(out_pitch.questions), 3)
        self.assertLessEqual(len(out_pitch.questions), 4)

        gdd_text = Path("tests/sample_gdds/magic_sharehouse_v1.md").read_text(encoding="utf-8")
        itype2, secs2 = anchor_document(gdd_text)
        pv_gdd = ProposalVersion.objects.create(
            project=proj, candidate_name="测试GDD", version_number=1, input_type=itype2, raw_content=gdd_text, anchored_sections=secs2
        )
        out_gdd = run_clarification(pv_gdd)
        self.assertFalse(out_gdd.need_clarification)

    def test_full_single_and_rereview_diff_pipeline(self):
        proj = Project.objects.create(title="魔法合租屋测试", mode="single", team_size=2, dev_days=14)
        v1_text = Path("tests/sample_gdds/magic_sharehouse_v1.md").read_text(encoding="utf-8")
        v2_text = Path("tests/sample_gdds/magic_sharehouse_v2.md").read_text(encoding="utf-8")

        t1, s1 = anchor_document(v1_text)
        pv1 = ProposalVersion.objects.create(
            project=proj, candidate_name="魔法合租屋", version_number=1, input_type=t1, raw_content=v1_text, anchored_sections=s1
        )
        run1 = ReviewRun.objects.create(project=proj)
        run1.proposal_versions.add(pv1)
        execute_review_run(run1.id)
        run1.refresh_from_db()

        self.assertEqual(run1.status, "completed")
        self.assertIn("gameplay", run1.raw_role_outputs)
        self.assertIn("feasibility", run1.raw_role_outputs)
        self.assertIn(run1.final_report["verdict"], ("go_with_prototype", "cut_scope_first", "pivot_or_drop"))
        self.assertGreaterEqual(len(run1.final_report["disagreements"]), 1)
        self.assertGreaterEqual(len(run1.final_report["prototype_task"]["acceptance_criteria"]), 3)
        self.assertEqual(run1.citation_stats["section_accuracy"], 100.0)
        self.assertGreater(run1.token_usage.get("total_tokens", 0), 0)
        self.assertIn("gameplay", run1.token_usage.get("stages", {}))

        # Now run v2 re-review diff linked to run1
        t2, s2 = anchor_document(v2_text)
        pv2 = ProposalVersion.objects.create(
            project=proj, candidate_name="魔法合租屋", version_number=2, input_type=t2, raw_content=v2_text, anchored_sections=s2
        )
        run2 = ReviewRun.objects.create(project=proj, previous_run=run1)
        run2.proposal_versions.add(pv2)
        execute_review_run(run2.id)
        run2.refresh_from_db()

        self.assertEqual(run2.status, "completed")
        self.assertTrue(run2.re_review_diff)
        self.assertEqual(len(run2.re_review_diff["tracked_risks"]), len(run1.final_report["open_risks"]))
        self.assertTrue(run2.re_review_diff["ready_for_prototype"])

    def test_compare_mode_ranks_candidates(self):
        proj = Project.objects.create(title="对比测试", mode="compare", team_size=2, dev_days=14)
        p1_text = Path("tests/sample_gdds/magic_sharehouse_v2.md").read_text(encoding="utf-8")
        p2_text = Path("tests/sample_gdds/horror_convenience_store.md").read_text(encoding="utf-8")

        pv1 = ProposalVersion.objects.create(
            project=proj, candidate_name="魔法合租屋", version_number=1, input_type="gdd",
            raw_content=p1_text, anchored_sections=anchor_document(p1_text)[1]
        )
        pv2 = ProposalVersion.objects.create(
            project=proj, candidate_name="怪谈便利店", version_number=1, input_type="gdd",
            raw_content=p2_text, anchored_sections=anchor_document(p2_text)[1]
        )
        run = ReviewRun.objects.create(project=proj)
        run.proposal_versions.add(pv1, pv2)
        execute_review_run(run.id)
        run.refresh_from_db()

        self.assertEqual(run.status, "completed")
        self.assertEqual(len(run.final_report["candidate_rankings"]), 2)
        self.assertTrue(run.final_report["recommended_candidate"])

    def test_citation_validator_filters_hallucinations(self):
        proj = Project.objects.create(title="校验测试", mode="single")
        pv = ProposalVersion.objects.create(
            project=proj,
            candidate_name="主方案",
            version_number=1,
            input_type="gdd",
            raw_content="## 玩法\n两位租客夜间冲突。",
            anchored_sections=[{"id": "SEC-01", "heading": "玩法", "text": "两位租客夜间冲突。"}],
        )
        final_report = {
            "open_risks": [
                {
                    "risk_id": "R-01",
                    "title": "测试风险",
                    "severity": "high",
                    "analysis": "分析",
                    "citations": [
                        {"section_id": "SEC-01", "quote": "两位租客夜间冲突"},
                        {"section_id": "SEC-99", "quote": "完全编造的不存在内容"},
                    ],
                }
            ]
        }
        stats = validate_and_ground_outputs([pv], {}, final_report)
        self.assertEqual(stats["total"], 2)
        self.assertEqual(stats["valid_section"], 1)
        self.assertEqual(stats["dropped_hallucinated"], 1)
        self.assertEqual(len(final_report["open_risks"][0]["citations"]), 1)

    def test_ab_eval_runner_exports_csv_and_markdown(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            res = run_ab_evaluation(Path("tests/sample_gdds"), output_dir=Path(tmpdir))
            self.assertEqual(res["cases_evaluated"], 3)
            self.assertEqual(res["runs_total"], 9)
            self.assertTrue(Path(res["csv_path"]).exists())
            self.assertTrue(Path(res["md_path"]).exists())
            self.assertIn("multi_model_parallel", Path(res["md_path"]).read_text(encoding="utf-8"))

    def test_spark_benchmark_command_dry_run(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            out_md = Path(tmpdir) / "spark_bench.md"
            call_command("benchmark_spark", "--dry-run", "--runs", "2", "--output", str(out_md))
            self.assertTrue(out_md.exists())
            content = out_md.read_text(encoding="utf-8")
            self.assertIn("DGX Spark", content)
            self.assertIn("100.0%", content)
