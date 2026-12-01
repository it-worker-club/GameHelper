"""项目与评审报告的隐私隔离与访问控制（支持游客会话隔离 + 登录用户私有空间 + 公开示范样例）。"""
from django.db.models import Q, QuerySet
from django.http import HttpRequest

from apps.proposals.models import Project
from apps.reviews.models import ReviewRun


def ensure_session_key(request: HttpRequest) -> str:
    """确保当前浏览器拥有稳定的 session_key，用于隔离不同游客的草稿项目。"""
    if not request.session.session_key:
        request.session.create()
    return request.session.session_key or ""


def visible_projects_qs(request: HttpRequest) -> QuerySet:
    """返回当前访问者可见的项目：公开内置样例 + 自己的私有项目（或当前游客会话项目）。"""
    public_q = ~Q(demo_slug="")
    if request.user.is_authenticated:
        if request.user.is_staff:
            return Project.objects.all()
        return Project.objects.filter(public_q | Q(owner=request.user))

    sk = request.session.session_key or ""
    if sk:
        return Project.objects.filter(public_q | Q(owner__isnull=True, session_key=sk))
    return Project.objects.filter(public_q)


def visible_runs_qs(request: HttpRequest) -> QuerySet:
    """返回当前访问者可见的评审任务列表。"""
    proj_ids = visible_projects_qs(request).values_list("id", flat=True)
    return ReviewRun.objects.filter(project_id__in=proj_ids)


def can_access_project(request: HttpRequest, project: Project) -> bool:
    """判断当前访问者是否有权查看该项目及其报告。"""
    if project.demo_slug:
        return True
    if request.user.is_authenticated:
        if request.user.is_staff:
            return True
        if project.owner_id == request.user.id:
            return True
        # Legacy pre-auth projects (neither owner nor session_key) remain readable
        return project.owner_id is None and not project.session_key

    sk = request.session.session_key or ""
    if project.owner_id is not None:
        return False
    if project.session_key:
        return project.session_key == sk
    return True


def can_modify_project(request: HttpRequest, project: Project) -> bool:
    """判断当前访问者是否有权修改/删除该项目。"""
    if project.demo_slug:
        return bool(request.user.is_authenticated and request.user.is_staff)
    return can_access_project(request, project)


def adopt_guest_projects(request: HttpRequest, user) -> int:
    """游客注册或登录时，将其当前浏览器会话中创建的项目自动归属到其私有账号。"""
    sk = request.session.session_key or ""
    if not sk:
        return 0
    return Project.objects.filter(
        owner__isnull=True,
        session_key=sk,
        demo_slug="",
    ).update(owner=user)
