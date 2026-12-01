"""GameHelper REST API 与 SSE 流式推送端点（对齐设计文档第 7 节）。"""
import json
import queue
from typing import Any, Dict, List

from pathlib import Path
from django.conf import settings
from django.contrib.auth import authenticate, get_user_model, login, logout
from django.http import HttpRequest, HttpResponse, JsonResponse, StreamingHttpResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.llm_registry.client import (
    EphemeralLLMProfile,
    _normalize_base_url,
    ensure_default_profiles,
    parse_byok_header,
    resolve_profile_for_role,
)
from apps.llm_registry.models import LLMProfile, UserLLMProfile
from apps.proposals.demo_cases import load_demo_case
from apps.proposals.models import Project, ProposalVersion
from apps.proposals.parser import anchor_document
from apps.reviews.eval_runner import run_ab_evaluation
from apps.reviews.exporter import export_diff_markdown, export_report_markdown
from apps.reviews.models import ReviewRun
from apps.reviews.pipeline import (
    execute_review_run,
    launch_review_run_async,
    run_clarification,
    smoke_test_profile,
    subscribe_run_events,
    unsubscribe_run_events,
)
from .access import (
    adopt_guest_projects,
    can_access_project,
    can_modify_project,
    ensure_session_key,
    visible_projects_qs,
)

User = get_user_model()


def _parse_json_body(request: HttpRequest) -> Dict[str, Any]:
    if not request.body:
        return {}
    try:
        return json.loads(request.body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return {}


@csrf_exempt
@require_http_methods(["GET", "POST"])
def projects_endpoint(request: HttpRequest) -> JsonResponse:
    """GET /api/projects/ 列表 | POST /api/projects/ 创建项目（按登录用户或游客会话隔离）。"""
    if request.method == "GET":
        projects = visible_projects_qs(request)[:25]
        data = []
        for p in projects:
            latest_run = p.review_runs.first()
            data.append(
                {
                    "id": p.id,
                    "title": p.title,
                    "mode": p.mode,
                    "team_size": p.team_size,
                    "dev_days": p.dev_days,
                    "target_platform": p.target_platform,
                    "extra_constraints": p.extra_constraints,
                    "is_private": bool(p.owner_id),
                    "latest_run_id": latest_run.id if latest_run else None,
                    "latest_status": latest_run.status if latest_run else None,
                    "created_at": p.created_at.isoformat(),
                }
            )
        return JsonResponse({"projects": data})

    body = _parse_json_body(request)
    title = str(body.get("title") or "").strip() or "未命名立项方案"
    mode = body.get("mode", "single")
    if mode not in ("single", "compare"):
        mode = "single"

    try:
        team_size = max(1, min(100, int(body.get("team_size", 2))))
    except (TypeError, ValueError):
        team_size = 2
    try:
        dev_days = max(1, min(365, int(body.get("dev_days", 14))))
    except (TypeError, ValueError):
        dev_days = 14

    target_platform = str(body.get("target_platform") or "Web / PC").strip()[:100]
    extra_constraints = str(body.get("extra_constraints") or "").strip()

    owner = request.user if request.user.is_authenticated else None
    session_key = "" if owner else ensure_session_key(request)

    project = Project.objects.create(
        owner=owner,
        session_key=session_key,
        title=title[:200],
        mode=mode,
        team_size=team_size,
        dev_days=dev_days,
        target_platform=target_platform,
        extra_constraints=extra_constraints,
    )
    return JsonResponse(
        {
            "id": project.id,
            "title": project.title,
            "mode": project.mode,
            "team_size": project.team_size,
            "dev_days": project.dev_days,
            "target_platform": project.target_platform,
            "extra_constraints": project.extra_constraints,
            "is_private": bool(owner),
        },
        status=201,
    )


@csrf_exempt
@require_POST
def project_versions_endpoint(request: HttpRequest, project_id: int) -> JsonResponse:
    """POST /api/projects/{id}/versions/ 提交初稿或新版本（自动执行 parser.py 段落锚定）。"""
    project = get_object_or_404(Project, id=project_id)
    if not can_access_project(request, project):
        return JsonResponse({"error": "无权访问该私有项目"}, status=403)
    body = _parse_json_body(request)

    candidates = body.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        raw_content = str(body.get("raw_content") or "").strip()
        if not raw_content:
            return JsonResponse({"error": "策划案或创意内容不能为空"}, status=400)
        candidates = [
            {
                "candidate_name": str(body.get("candidate_name") or project.title or "主方案").strip()[:120],
                "raw_content": raw_content,
                "input_type": body.get("input_type"),
                "clarification_qa": body.get("clarification_qa") or [],
            }
        ]

    created_versions: List[Dict[str, Any]] = []
    for idx, item in enumerate(candidates, start=1):
        raw_content = str(item.get("raw_content") or "").strip()
        if not raw_content:
            continue
        cand_name = str(item.get("candidate_name") or f"候选方案 {idx}").strip()[:120]
        latest = (
            ProposalVersion.objects.filter(project=project, candidate_name=cand_name)
            .order_by("-version_number")
            .first()
        )
        next_ver = (latest.version_number + 1) if latest else 1
        resolved_type, anchored = anchor_document(raw_content, item.get("input_type"))
        pv = ProposalVersion.objects.create(
            project=project,
            candidate_name=cand_name,
            version_number=next_ver,
            input_type=resolved_type,
            raw_content=raw_content,
            anchored_sections=anchored,
            clarification_qa=item.get("clarification_qa") or [],
        )
        created_versions.append(
            {
                "id": pv.id,
                "candidate_name": pv.candidate_name,
                "version_number": pv.version_number,
                "input_type": pv.input_type,
                "section_count": len(anchored),
                "anchored_sections": anchored,
            }
        )

    if not created_versions:
        return JsonResponse({"error": "未提交任何有效候选方案内容"}, status=400)

    resp: Dict[str, Any] = {
        "project_id": project.id,
        "versions": created_versions,
        # Convenience top-level fields for single-version callers
        "id": created_versions[0]["id"],
        "version_number": created_versions[0]["version_number"],
        "input_type": created_versions[0]["input_type"],
        "section_count": created_versions[0]["section_count"],
        "anchored_sections": created_versions[0]["anchored_sections"],
    }
    return JsonResponse(resp, status=201)


@csrf_exempt
@require_POST
def version_clarify_endpoint(request: HttpRequest, version_id: int) -> JsonResponse:
    """POST /api/versions/{id}/clarify/
    - 若传入 answers 列表：保存用户澄清回答并返回确认；
    - 否则：调用 Clarify Agent 检查是否需要追问并返回问题列表（优先使用用户 BYOK / 云端私钥）。
    """
    version = get_object_or_404(ProposalVersion.objects.select_related("project"), id=version_id)
    if not can_access_project(request, version.project):
        return JsonResponse({"error": "无权访问该私有项目"}, status=403)
    body = _parse_json_body(request)

    if "answers" in body and isinstance(body["answers"], list):
        cleaned_qa = []
        for item in body["answers"]:
            if isinstance(item, dict) and item.get("q"):
                cleaned_qa.append(
                    {
                        "q": str(item.get("q", "")).strip(),
                        "a": str(item.get("a", "")).strip(),
                    }
                )
        version.clarification_qa = cleaned_qa
        version.save(update_fields=["clarification_qa"])
        return JsonResponse({"version_id": version.id, "saved": True, "clarification_qa": cleaned_qa})

    byok_map = parse_byok_header(request)
    clarify_profile = resolve_profile_for_role("clarifier", user=request.user, byok_map=byok_map)
    clarify_out = run_clarification(version, profile=clarify_profile)
    return JsonResponse(
        {
            "version_id": version.id,
            "input_type": version.input_type,
            **clarify_out.model_dump(),
        }
    )


@csrf_exempt
@require_POST
def project_reviews_endpoint(request: HttpRequest, project_id: int) -> JsonResponse:
    """POST /api/projects/{id}/reviews/ 触发异步评审任务（支持 BYOK / 用户私钥 / 系统默认与复评模式）。"""
    project = get_object_or_404(Project, id=project_id)
    if not can_access_project(request, project):
        return JsonResponse({"error": "无权访问该私有项目"}, status=403)
    body = _parse_json_body(request)

    version_ids = body.get("version_ids") or []
    if version_ids:
        versions = list(ProposalVersion.objects.filter(project=project, id__in=version_ids))
    else:
        seen = set()
        versions = []
        for pv in project.versions.all():
            if pv.candidate_name not in seen:
                seen.add(pv.candidate_name)
                versions.append(pv)

    if not versions:
        return JsonResponse({"error": "该项目下尚无可供评审的方案版本"}, status=400)

    previous_run = None
    prev_id = body.get("previous_run_id")
    if prev_id:
        previous_run = ReviewRun.objects.filter(id=prev_id, project=project).first()

    ensure_default_profiles()
    byok_map = parse_byok_header(request)

    def _split_model_selection(raw_val: Any) -> tuple[Any, Any]:
        """支持 'user:5' (用户加密私钥) 或 'sys:3' / 3 (系统配置)。"""
        if raw_val is None or raw_val == "":
            return None, None
        s = str(raw_val).strip()
        if s.startswith("user:"):
            try:
                return None, int(s.split(":", 1)[1])
            except ValueError:
                return None, None
        if s.startswith("sys:"):
            try:
                return int(s.split(":", 1)[1]), None
            except ValueError:
                return None, None
        try:
            return int(s), None
        except ValueError:
            return None, None

    gp_sys, gp_usr = _split_model_selection(body.get("gameplay_model_id"))
    fb_sys, fb_usr = _split_model_selection(body.get("feasibility_model_id"))
    syn_sys, syn_usr = _split_model_selection(body.get("synthesizer_model_id"))

    gp_profile = resolve_profile_for_role(
        "gameplay", requested_id=gp_sys, user=request.user, user_profile_id=gp_usr, byok_map=byok_map
    )
    fb_profile = resolve_profile_for_role(
        "feasibility", requested_id=fb_sys, user=request.user, user_profile_id=fb_usr, byok_map=byok_map
    )
    syn_profile = resolve_profile_for_role(
        "synthesizer", requested_id=syn_sys, user=request.user, user_profile_id=syn_usr, byok_map=byok_map
    )

    eval_tag = str(body.get("eval_tag") or "multi_model")[:50]

    run = ReviewRun.objects.create(
        project=project,
        previous_run=previous_run,
        eval_tag=eval_tag,
        gameplay_model=gp_profile if isinstance(gp_profile, LLMProfile) else None,
        feasibility_model=fb_profile if isinstance(fb_profile, LLMProfile) else None,
        synthesizer_model=syn_profile if isinstance(syn_profile, LLMProfile) else None,
        status="pending",
    )
    run.proposal_versions.add(*versions)

    overrides = {}
    if not isinstance(gp_profile, LLMProfile):
        overrides["gameplay"] = gp_profile
    if not isinstance(fb_profile, LLMProfile):
        overrides["feasibility"] = fb_profile
    if not isinstance(syn_profile, LLMProfile):
        overrides["synthesizer"] = syn_profile

    if body.get("sync") is True:
        execute_review_run(run.id, profile_overrides=overrides or None)
        run.refresh_from_db()
    else:
        launch_review_run_async(run.id, profile_overrides=overrides or None)

    has_prev = previous_run is not None
    is_sim = any(
        getattr(p, "provider", "") == "demo_simulator" or not getattr(p, "is_live_ready", False)
        for p in (gp_profile, fb_profile, syn_profile)
    )
    key_source = (
        "byok"
        if any(getattr(p, "source_tag", "") == "byok" for p in (gp_profile, fb_profile, syn_profile))
        else ("user_vault" if overrides else "system")
    )
    return JsonResponse(
        {
            "run_id": run.id,
            "status": run.status,
            "is_rereview": has_prev,
            "is_simulated": is_sim,
            "key_source": key_source,
            "models": {
                "gameplay": gp_profile.model_name,
                "feasibility": fb_profile.model_name,
                "synthesizer": syn_profile.model_name,
            },
            "stream_url": f"/api/reviews/{run.id}/stream/",
            "detail_url": f"/api/reviews/{run.id}/",
            "report_url": f"/runs/{run.id}/diff/" if has_prev else f"/runs/{run.id}/",
        },
        status=201,
    )


@require_GET
def review_stream_endpoint(request: HttpRequest, run_id: int) -> StreamingHttpResponse:
    """GET /api/reviews/{run_id}/stream/ SSE 实时推送并行评审阶段进度。"""
    run = get_object_or_404(ReviewRun.objects.select_related("project"), id=run_id)
    if not can_access_project(request, run.project):
        return JsonResponse({"error": "无权访问该私有评审流"}, status=403)

    def _format_sse(event_name: str, data: Dict[str, Any]) -> str:
        return f"event: {event_name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"

    def event_stream():
        # Subscribe BEFORE reading existing log so we don't miss events
        q = subscribe_run_events(run_id)
        try:
            fresh = ReviewRun.objects.get(id=run_id)
            sent_keys = set()
            for item in fresh.progress_log or []:
                key = (item.get("event"), item.get("role"), item.get("ts"))
                sent_keys.add(key)
                yield _format_sse(item.get("event", "progress"), item)

            if fresh.status in ("completed", "failed"):
                if fresh.status == "completed" and not any(
                    i.get("event") == "completed" for i in (fresh.progress_log or [])
                ):
                    yield _format_sse(
                        "completed",
                        {
                            "run_id": fresh.id,
                            "verdict": fresh.final_report.get("verdict"),
                            "latency_ms": fresh.latency_ms,
                            "has_diff": bool(fresh.re_review_diff),
                            "redirect_url": f"/runs/{fresh.id}/diff/"
                            if fresh.re_review_diff
                            else f"/runs/{fresh.id}/",
                        },
                    )
                elif fresh.status == "failed":
                    yield _format_sse("failed", {"error": fresh.error_message})
                return

            # Stream live events until terminal event or timeout (180s)
            deadline_ticks = 18
            for _ in range(deadline_ticks):
                try:
                    ev = q.get(timeout=10.0)
                    key = (ev.get("event"), ev.get("role"), ev.get("ts"))
                    if key in sent_keys:
                        continue
                    sent_keys.add(key)
                    yield _format_sse(ev.get("event", "progress"), ev)
                    if ev.get("event") in ("completed", "failed"):
                        return
                except queue.Empty:
                    # Re-check DB state in case event occurred across workers
                    check = ReviewRun.objects.filter(id=run_id).values(
                        "status", "final_report", "re_review_diff", "latency_ms", "error_message"
                    ).first()
                    if check and check["status"] == "completed":
                        yield _format_sse(
                            "completed",
                            {
                                "run_id": run_id,
                                "verdict": (check["final_report"] or {}).get("verdict"),
                                "latency_ms": check["latency_ms"],
                                "has_diff": bool(check["re_review_diff"]),
                                "redirect_url": f"/runs/{run_id}/diff/"
                                if check["re_review_diff"]
                                else f"/runs/{run_id}/",
                            },
                        )
                        return
                    if check and check["status"] == "failed":
                        yield _format_sse("failed", {"error": check["error_message"]})
                        return
                    yield ": keepalive\n\n"
        finally:
            unsubscribe_run_events(run_id, q)

    resp = StreamingHttpResponse(event_stream(), content_type="text/event-stream")
    resp["Cache-Control"] = "no-cache"
    resp["X-Accel-Buffering"] = "no"
    return resp


@require_GET
def review_detail_endpoint(request: HttpRequest, run_id: int) -> JsonResponse:
    """GET /api/reviews/{run_id}/ 获取完整结构化报告、引用锚点与复评 Diff。"""
    run = get_object_or_404(
        ReviewRun.objects.select_related(
            "project", "previous_run", "gameplay_model", "feasibility_model", "synthesizer_model"
        ).prefetch_related("proposal_versions"),
        id=run_id,
    )
    if not can_access_project(request, run.project):
        return JsonResponse({"error": "无权查看该私有评审报告"}, status=403)
    versions_data = [
        {
            "id": pv.id,
            "candidate_name": pv.candidate_name,
            "version_number": pv.version_number,
            "input_type": pv.input_type,
            "raw_content": pv.raw_content,
            "anchored_sections": pv.anchored_sections,
            "clarification_qa": pv.clarification_qa,
        }
        for pv in run.proposal_versions.all()
    ]
    return JsonResponse(
        {
            "id": run.id,
            "status": run.status,
            "eval_tag": run.eval_tag,
            "is_simulated": run.is_simulated,
            "previous_run_id": run.previous_run_id,
            "latency_ms": run.latency_ms,
            "error_message": run.error_message,
            "created_at": run.created_at.isoformat(),
            "project": {
                "id": run.project.id,
                "title": run.project.title,
                "mode": run.project.mode,
                "team_size": run.project.team_size,
                "dev_days": run.project.dev_days,
                "target_platform": run.project.target_platform,
                "extra_constraints": run.project.extra_constraints,
            },
            "models": {
                "gameplay": run.gameplay_model.model_name if run.gameplay_model else None,
                "feasibility": run.feasibility_model.model_name if run.feasibility_model else None,
                "synthesizer": run.synthesizer_model.model_name if run.synthesizer_model else None,
            },
            "versions": versions_data,
            "raw_role_outputs": run.raw_role_outputs,
            "final_report": run.final_report,
            "re_review_diff": run.re_review_diff,
            "citation_stats": run.citation_stats,
            "token_usage": run.token_usage,
        }
    )


@csrf_exempt
@require_http_methods(["DELETE"])
def project_detail_endpoint(request: HttpRequest, project_id: int) -> JsonResponse:
    """DELETE /api/projects/{id}/ 删除指定项目及其评审记录（受所有权保护）。"""
    project = get_object_or_404(Project, id=project_id)
    if not can_modify_project(request, project):
        return JsonResponse({"error": "无权删除该项目"}, status=403)
    title = project.title
    project.delete()
    return JsonResponse({"deleted": True, "project_id": project_id, "title": title})


@require_GET
def review_export_md_endpoint(request: HttpRequest, run_id: int) -> HttpResponse:
    """GET /api/reviews/{run_id}/export.md 导出完整结构化 Markdown 评审报告。"""
    run = get_object_or_404(
        ReviewRun.objects.select_related(
            "project", "gameplay_model", "feasibility_model", "synthesizer_model"
        ).prefetch_related("proposal_versions"),
        id=run_id,
    )
    if not can_access_project(request, run.project):
        return JsonResponse({"error": "无权导出该私有报告"}, status=403)
    md = export_report_markdown(run)
    resp = HttpResponse(md, content_type="text/markdown; charset=utf-8")
    resp["Content-Disposition"] = f'attachment; filename="gamehelper-review-run-{run.id}.md"'
    return resp


@require_GET
def review_export_diff_md_endpoint(request: HttpRequest, run_id: int) -> HttpResponse:
    """GET /api/reviews/{run_id}/diff.md 导出改稿复评 Diff Markdown。"""
    run = get_object_or_404(ReviewRun.objects.select_related("project"), id=run_id)
    if not can_access_project(request, run.project):
        return JsonResponse({"error": "无权导出该私有报告"}, status=403)
    if not run.re_review_diff:
        return JsonResponse({"error": "该评审任务不包含改稿复评 Diff"}, status=404)
    md = export_diff_markdown(run)
    resp = HttpResponse(md, content_type="text/markdown; charset=utf-8")
    resp["Content-Disposition"] = f'attachment; filename="gamehelper-diff-run-{run.id}.md"'
    return resp


@csrf_exempt
@require_http_methods(["PATCH", "POST"])
def review_checklist_endpoint(request: HttpRequest, run_id: int) -> JsonResponse:
    """PATCH /api/reviews/{run_id}/checklist/ 持久化原型验收 Checklist 勾选状态。"""
    run = get_object_or_404(ReviewRun.objects.select_related("project"), id=run_id)
    if not can_access_project(request, run.project):
        return JsonResponse({"error": "无权修改该私有报告"}, status=403)
    body = _parse_json_body(request)
    done_indices = body.get("done_indices")
    if not isinstance(done_indices, list):
        return JsonResponse({"error": "done_indices 必须为整数数组"}, status=400)
    cleaned = sorted({int(i) for i in done_indices if isinstance(i, int) and i >= 0})
    report = dict(run.final_report or {})
    report["_checklist_done"] = cleaned
    run.final_report = report
    run.save(update_fields=["final_report"])
    return JsonResponse({"run_id": run.id, "done_indices": cleaned})


@csrf_exempt
@require_POST
def model_profile_test_endpoint(request: HttpRequest, profile_id: int) -> JsonResponse:
    """POST /api/models/profile/{id}/test/ 对指定模型执行连通性与结构化输出冒烟测试。"""
    profile = get_object_or_404(LLMProfile, id=profile_id)
    result = smoke_test_profile(profile)
    return JsonResponse({"profile_id": profile.id, "name": profile.name, **result})


@csrf_exempt
@require_http_methods(["DELETE"])
def model_profile_delete_endpoint(request: HttpRequest, profile_id: int) -> JsonResponse:
    """DELETE /api/models/profile/{id}/ 删除自定义模型配置（保留内置演示模拟器）。"""
    profile = get_object_or_404(LLMProfile, id=profile_id)
    if profile.provider == "demo_simulator":
        return JsonResponse({"error": "内置演示引擎配置不可删除"}, status=400)
    name = profile.name
    profile.delete()
    return JsonResponse({"deleted": True, "profile_id": profile_id, "name": name})


# ---------------------------------------------------------------------------
# Lightweight Account System (Optional Registration/Login + Guest Adoption)
# ---------------------------------------------------------------------------
@csrf_exempt
@require_POST
def auth_register_endpoint(request: HttpRequest) -> JsonResponse:
    body = _parse_json_body(request)
    username = str(body.get("username") or "").strip()
    password = str(body.get("password") or "")
    email = str(body.get("email") or "").strip()

    if len(username) < 2 or len(username) > 32:
        return JsonResponse({"error": "用户名长度需在 2~32 个字符之间"}, status=400)
    if len(password) < 6:
        return JsonResponse({"error": "密码至少需要 6 位字符"}, status=400)
    if User.objects.filter(username__iexact=username).exists():
        return JsonResponse({"error": "该用户名已被注册，请换一个或直接登录"}, status=409)

    user = User.objects.create_user(username=username, password=password, email=email)
    adopted = adopt_guest_projects(request, user)
    login(request, user)
    return JsonResponse(
        {
            "authenticated": True,
            "username": user.username,
            "adopted_projects": adopted,
        },
        status=201,
    )


@csrf_exempt
@require_POST
def auth_login_endpoint(request: HttpRequest) -> JsonResponse:
    body = _parse_json_body(request)
    username = str(body.get("username") or "").strip()
    password = str(body.get("password") or "")
    user = authenticate(request, username=username, password=password)
    if user is None:
        return JsonResponse({"error": "用户名或密码不正确"}, status=401)
    adopted = adopt_guest_projects(request, user)
    login(request, user)
    return JsonResponse(
        {
            "authenticated": True,
            "username": user.username,
            "adopted_projects": adopted,
        }
    )


@csrf_exempt
@require_POST
def auth_logout_endpoint(request: HttpRequest) -> JsonResponse:
    logout(request)
    return JsonResponse({"authenticated": False})


@require_GET
def auth_me_endpoint(request: HttpRequest) -> JsonResponse:
    if request.user.is_authenticated:
        vault_count = UserLLMProfile.objects.filter(owner=request.user, is_active=True).count()
        return JsonResponse(
            {
                "authenticated": True,
                "username": request.user.username,
                "vault_count": vault_count,
            }
        )
    return JsonResponse({"authenticated": False, "username": None, "vault_count": 0})


# ---------------------------------------------------------------------------
# User Cloud Encrypted Key Vault & Ephemeral Browser BYOK Test
# ---------------------------------------------------------------------------
@csrf_exempt
@require_POST
def byok_test_endpoint(request: HttpRequest) -> JsonResponse:
    """POST /api/models/byok/test/ 零落库测试浏览器 BYOK 密钥连通性与结构化输出。"""
    body = _parse_json_body(request)
    base_url = _normalize_base_url(str(body.get("base_url") or ""))
    model_name = str(body.get("model_name") or "").strip()
    api_key = str(body.get("api_key") or "").strip()
    if not base_url or not model_name or not api_key:
        return JsonResponse({"ok": False, "detail": "请填写完整的 Base URL、模型名与 API Key"}, status=400)

    ephemeral = EphemeralLLMProfile(
        name=f"BYOK ({model_name})",
        base_url=base_url,
        model_name=model_name,
        api_key=api_key,
        supports_json_schema=bool(body.get("supports_json_schema", False)),
    )
    result = smoke_test_profile(ephemeral)
    return JsonResponse(result)


@csrf_exempt
@require_http_methods(["GET", "POST"])
def user_model_profile_endpoint(request: HttpRequest) -> JsonResponse:
    """登录用户的云端 Fernet 加密密钥库 CRUD（绝不返回明文 Key）。"""
    if not request.user.is_authenticated:
        return JsonResponse({"error": "请先登录后再将密钥加密同步到云端（游客可使用浏览器本地 BYOK）"}, status=401)

    if request.method == "GET":
        items = [
            {
                "id": p.id,
                "name": p.name,
                "provider": p.provider,
                "base_url": p.base_url,
                "model_name": p.model_name,
                "masked_api_key": p.masked_api_key,
                "default_role": p.default_role,
                "supports_json_schema": p.supports_json_schema,
                "is_active": p.is_active,
            }
            for p in UserLLMProfile.objects.filter(owner=request.user)
        ]
        return JsonResponse({"profiles": items})

    body = _parse_json_body(request)
    name = str(body.get("name") or "").strip()
    base_url = _normalize_base_url(str(body.get("base_url") or ""))
    model_name = str(body.get("model_name") or "").strip()
    raw_key = str(body.get("api_key") or "").strip()
    provider = body.get("provider", "openai_compatible")
    if provider not in ("openai_compatible", "vllm_local"):
        provider = "openai_compatible"

    if not name or not base_url or not model_name:
        return JsonResponse({"error": "配置名称、Base URL 与模型名为必填项"}, status=400)
    if provider == "openai_compatible" and not raw_key:
        existing = UserLLMProfile.objects.filter(owner=request.user, name=name[:100]).first()
        if not existing or not existing.encrypted_api_key:
            return JsonResponse({"error": "云端 API 配置必须填写 API Key"}, status=400)

    prof, created = UserLLMProfile.objects.get_or_create(
        owner=request.user,
        name=name[:100],
        defaults={
            "provider": provider,
            "base_url": base_url,
            "model_name": model_name[:120],
            "supports_json_schema": bool(body.get("supports_json_schema", False)),
            "default_role": str(body.get("default_role") or "")[:20],
            "is_active": bool(body.get("is_active", True)),
        },
    )
    if not created:
        prof.provider = provider
        prof.base_url = base_url
        prof.model_name = model_name[:120]
        prof.supports_json_schema = bool(body.get("supports_json_schema", False))
        prof.default_role = str(body.get("default_role") or "")[:20]
        prof.is_active = bool(body.get("is_active", True))
    if raw_key:
        prof.set_api_key(raw_key)
    prof.save()

    return JsonResponse(
        {
            "id": prof.id,
            "name": prof.name,
            "masked_api_key": prof.masked_api_key,
            "created": created,
        },
        status=201 if created else 200,
    )


@csrf_exempt
@require_POST
def user_model_profile_test_endpoint(request: HttpRequest, profile_id: int) -> JsonResponse:
    if not request.user.is_authenticated:
        return JsonResponse({"error": "请先登录"}, status=401)
    prof = get_object_or_404(UserLLMProfile, id=profile_id, owner=request.user)
    result = smoke_test_profile(prof)
    return JsonResponse({"profile_id": prof.id, "name": prof.name, **result})


@csrf_exempt
@require_http_methods(["DELETE"])
def user_model_profile_delete_endpoint(request: HttpRequest, profile_id: int) -> JsonResponse:
    if not request.user.is_authenticated:
        return JsonResponse({"error": "请先登录"}, status=401)
    prof = get_object_or_404(UserLLMProfile, id=profile_id, owner=request.user)
    name = prof.name
    prof.delete()
    return JsonResponse({"deleted": True, "profile_id": profile_id, "name": name})


@csrf_exempt
@require_POST
def eval_run_endpoint(request: HttpRequest) -> JsonResponse:
    """POST /api/eval/run/ 在 Web 评测实验室一键运行三策略 A/B 对照评测。"""
    body = _parse_json_body(request)
    strategies = body.get("strategies") or [
        "single_model_one_shot",
        "single_model_multi_role",
        "multi_model_parallel",
    ]
    valid_strats = [
        s for s in strategies
        if s in ("single_model_one_shot", "single_model_multi_role", "multi_model_parallel")
    ] or ["single_model_one_shot", "single_model_multi_role", "multi_model_parallel"]

    cases_dir = Path(settings.BASE_DIR) / "tests" / "sample_gdds"
    output_dir = Path(settings.BASE_DIR) / "eval_outputs"
    result = run_ab_evaluation(cases_dir=cases_dir, output_dir=output_dir, strategies=valid_strats)
    details_path = Path(result["json_path"])
    details = json.loads(details_path.read_text(encoding="utf-8")) if details_path.exists() else []
    return JsonResponse({**result, "details": details})


@require_GET
def eval_download_endpoint(request: HttpRequest, fmt: str) -> HttpResponse:
    """GET /api/eval/download/{csv|md}/ 下载最新 A/B 盲测结果。"""
    output_dir = Path(settings.BASE_DIR) / "eval_outputs"
    if fmt == "csv":
        fpath = output_dir / "ab_eval_metrics.csv"
        if not fpath.exists():
            return JsonResponse({"error": "尚无评测结果，请先运行一次 A/B 评测"}, status=404)
        resp = HttpResponse(fpath.read_bytes(), content_type="text/csv; charset=utf-8")
        resp["Content-Disposition"] = 'attachment; filename="gamehelper-ab-eval.csv"'
        return resp
    if fmt == "md":
        fpath = output_dir / "ab_eval_report.md"
        if not fpath.exists():
            return JsonResponse({"error": "尚无评测结果，请先运行一次 A/B 评测"}, status=404)
        resp = HttpResponse(fpath.read_text(encoding="utf-8"), content_type="text/markdown; charset=utf-8")
        resp["Content-Disposition"] = 'attachment; filename="gamehelper-ab-eval.md"'
        return resp
    return JsonResponse({"error": "仅支持 csv 或 md 格式"}, status=400)


@csrf_exempt
@require_POST
def demo_load_endpoint(request: HttpRequest, case_slug: str) -> JsonResponse:
    """POST /api/demo/load/{case_slug}/ 一键载入内置脱敏样例。"""
    try:
        result = load_demo_case(case_slug)
        return JsonResponse(result)
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=404)


@csrf_exempt
@require_POST
def model_profile_endpoint(request: HttpRequest) -> JsonResponse:
    """POST /api/models/profile/ 新增或更新 LLMProfile（仅保存环境变量名，绝不明文存 Key）。"""
    body = _parse_json_body(request)
    name = str(body.get("name") or "").strip()
    model_name = str(body.get("model_name") or "").strip()
    base_url = str(body.get("base_url") or "").strip()
    if not name or not model_name or not base_url:
        return JsonResponse({"error": "名称、模型名和 Base URL 为必填项"}, status=400)

    provider = body.get("provider", "openai_compatible")
    if provider not in ("openai_compatible", "vllm_local", "demo_simulator"):
        provider = "openai_compatible"

    profile, created = LLMProfile.objects.update_or_create(
        name=name[:100],
        defaults={
            "provider": provider,
            "base_url": base_url,
            "api_key_env": str(body.get("api_key_env") or "OPENAI_API_KEY").strip()[:100],
            "model_name": model_name[:120],
            "temperature": float(body.get("temperature", 0.2)),
            "max_tokens": int(body.get("max_tokens", 4096)),
            "supports_json_schema": bool(body.get("supports_json_schema", True)),
            "default_role": str(body.get("default_role") or "")[:20],
            "is_active": bool(body.get("is_active", True)),
        },
    )
    return JsonResponse(
        {
            "id": profile.id,
            "name": profile.name,
            "created": created,
            "is_live_ready": profile.is_live_ready,
        },
        status=201 if created else 200,
    )
