"""GameHelper 前端页面视图。"""
import json
from pathlib import Path
from django.conf import settings
from django.http import HttpRequest, HttpResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render

from apps.llm_registry.client import ensure_default_profiles, has_any_live_llm
from apps.llm_registry.models import LLMProfile, UserLLMProfile
from apps.proposals.demo_cases import DEMO_CATALOG
from apps.reviews.models import ReviewRun
from .access import can_access_project, visible_runs_qs


def health_view(request: HttpRequest) -> JsonResponse:
    return JsonResponse({"status": "ok", "service": "gamehelper"})


def workspace_view(request: HttpRequest) -> HttpResponse:
    ensure_default_profiles()
    recent_runs = (
        visible_runs_qs(request)
        .select_related("project", "gameplay_model", "feasibility_model")
        .prefetch_related("proposal_versions")
        .order_by("-created_at")[:12]
    )
    profiles = LLMProfile.objects.filter(is_active=True)
    user_profiles = (
        UserLLMProfile.objects.filter(owner=request.user, is_active=True)
        if request.user.is_authenticated
        else []
    )
    context = {
        "demo_catalog": DEMO_CATALOG,
        "recent_runs": recent_runs,
        "profiles": profiles,
        "user_profiles": user_profiles,
        "has_live_llm": has_any_live_llm(),
        "active_nav": "workspace",
    }
    return render(request, "web/workspace.html", context)


def report_view(request: HttpRequest, run_id: int) -> HttpResponse:
    run = get_object_or_404(
        ReviewRun.objects.select_related(
            "project", "previous_run", "gameplay_model", "feasibility_model", "synthesizer_model"
        ).prefetch_related("proposal_versions"),
        id=run_id,
    )
    if not can_access_project(request, run.project):
        return HttpResponseForbidden("该评审报告属于其他用户的私有项目，无权查看。")
    versions = list(run.proposal_versions.all())
    versions_json = json.dumps(
        [
            {
                "id": v.id,
                "candidate_name": v.candidate_name,
                "version_number": v.version_number,
                "input_type": v.input_type,
                "raw_content": v.raw_content,
                "anchored_sections": v.anchored_sections or [],
            }
            for v in versions
        ],
        ensure_ascii=False,
    )
    report_json = json.dumps(run.final_report or {}, ensure_ascii=False)
    role_outputs_json = json.dumps(run.raw_role_outputs or {}, ensure_ascii=False)
    follow_up_run = run.follow_up_runs.order_by("-created_at").first()
    project_runs = list(run.project.review_runs.order_by("created_at")[:10])

    # Build reverse map: section_id -> list of risk_ids citing it (for bidirectional anchor badges)
    section_risks: dict[str, list[str]] = {}
    for risk in (run.final_report or {}).get("open_risks", []):
        rid = risk.get("risk_id", "")
        for cit in risk.get("citations", []):
            sid = cit.get("section_id", "")
            if sid and rid and rid not in section_risks.setdefault(sid, []):
                section_risks[sid].append(rid)

    context = {
        "run": run,
        "project": run.project,
        "project_runs": project_runs,
        "versions": versions,
        "primary_version": versions[0] if versions else None,
        "report": run.final_report or {},
        "raw_roles": run.raw_role_outputs or {},
        "citation_stats": run.citation_stats or {},
        "token_usage": run.token_usage or {},
        "follow_up_run": follow_up_run,
        "versions_json": versions_json,
        "report_json": report_json,
        "role_outputs_json": role_outputs_json,
        "section_risks_json": json.dumps(section_risks, ensure_ascii=False),
        "demo_catalog": DEMO_CATALOG,
        "has_live_llm": has_any_live_llm(),
        "active_nav": "report",
    }
    return render(request, "web/report.html", context)


def diff_view(request: HttpRequest, run_id: int) -> HttpResponse:
    run = get_object_or_404(
        ReviewRun.objects.select_related(
            "project", "previous_run", "gameplay_model", "feasibility_model", "synthesizer_model"
        ).prefetch_related("proposal_versions"),
        id=run_id,
    )
    if not can_access_project(request, run.project):
        return HttpResponseForbidden("该复评报告属于其他用户的私有项目，无权查看。")
    if not run.re_review_diff and run.status == "completed":
        return redirect("web:report", run_id=run.id)

    versions = list(run.proposal_versions.all())
    diff = run.re_review_diff or {}
    tracked = diff.get("tracked_risks", [])
    resolved_count = sum(1 for r in tracked if r.get("status") == "resolved")
    partial_count = sum(1 for r in tracked if r.get("status") == "partially_addressed")
    open_count = sum(1 for r in tracked if r.get("status") == "still_open")
    total_tracked = max(1, len(tracked))

    versions_json = json.dumps(
        [
            {
                "id": v.id,
                "candidate_name": v.candidate_name,
                "version_number": v.version_number,
                "anchored_sections": v.anchored_sections or [],
            }
            for v in versions
        ],
        ensure_ascii=False,
    )

    project_runs = list(run.project.review_runs.order_by("created_at")[:10])
    context = {
        "run": run,
        "project": run.project,
        "project_runs": project_runs,
        "previous_run": run.previous_run,
        "versions": versions,
        "primary_version": versions[0] if versions else None,
        "diff": diff,
        "report": run.final_report or {},
        "citation_stats": run.citation_stats or {},
        "resolved_count": resolved_count,
        "partial_count": partial_count,
        "open_count": open_count,
        "resolved_pct": round((resolved_count / total_tracked) * 100, 1),
        "partial_pct": round((partial_count / total_tracked) * 100, 1),
        "open_pct": round((open_count / total_tracked) * 100, 1),
        "new_risks_count": len(diff.get("newly_introduced_risks", [])),
        "versions_json": versions_json,
        "demo_catalog": DEMO_CATALOG,
        "has_live_llm": has_any_live_llm(),
        "active_nav": "diff",
    }
    return render(request, "web/diff.html", context)


def eval_lab_view(request: HttpRequest) -> HttpResponse:
    ensure_default_profiles()
    cases_dir = Path(settings.BASE_DIR) / "tests" / "sample_gdds"
    sample_cases = []
    if cases_dir.exists():
        for fpath in sorted(cases_dir.glob("*")):
            if fpath.is_file() and fpath.suffix.lower() in (".md", ".txt"):
                text = fpath.read_text(encoding="utf-8")
                first_line = next((ln.lstrip("# ").strip() for ln in text.splitlines() if ln.strip()), fpath.stem)
                sample_cases.append(
                    {
                        "filename": fpath.name,
                        "title": first_line,
                        "chars": len(text),
                    }
                )

    details_path = Path(settings.BASE_DIR) / "eval_outputs" / "ab_eval_details.json"
    existing_details = []
    if details_path.exists():
        try:
            existing_details = json.loads(details_path.read_text(encoding="utf-8"))
        except ValueError:
            existing_details = []

    context = {
        "sample_cases": sample_cases,
        "existing_details_json": json.dumps(existing_details, ensure_ascii=False),
        "has_existing_eval": bool(existing_details),
        "has_live_llm": has_any_live_llm(),
        "demo_catalog": DEMO_CATALOG,
        "active_nav": "eval",
    }
    return render(request, "web/eval_lab.html", context)


def models_config_view(request: HttpRequest) -> HttpResponse:
    ensure_default_profiles()
    profiles = LLMProfile.objects.filter(is_active=True)
    user_profiles = (
        UserLLMProfile.objects.filter(owner=request.user)
        if request.user.is_authenticated
        else []
    )
    context = {
        "profiles": profiles,
        "user_profiles": user_profiles,
        "has_live_llm": has_any_live_llm(),
        "demo_catalog": DEMO_CATALOG,
        "active_nav": "models",
    }
    return render(request, "web/models_config.html", context)
