from django.conf import settings
from django.db import models


class Project(models.Model):
    MODE_CHOICES = [
        ("single", "单方案深评"),
        ("compare", "多候选横向对比"),
    ]

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="projects",
        help_text="登录用户的私有项目归属（留空表示游客会话项目或公开样例）",
    )
    session_key = models.CharField(
        max_length=64,
        blank=True,
        db_index=True,
        help_text="游客浏览器会话隔离标识",
    )
    title = models.CharField(max_length=200)
    mode = models.CharField(max_length=20, choices=MODE_CHOICES, default="single")
    team_size = models.PositiveIntegerField(default=2, help_text="团队人数")
    dev_days = models.PositiveIntegerField(default=14, help_text="首版可投入开发天数")
    target_platform = models.CharField(max_length=100, default="Web / PC")
    extra_constraints = models.TextField(
        blank=True,
        help_text="如：无专职美术、需单卡本地部署",
    )
    demo_slug = models.CharField(
        max_length=80,
        blank=True,
        db_index=True,
        help_text="内置样例标识（非样例留空）",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "立项项目"
        verbose_name_plural = "立项项目"

    def __str__(self) -> str:
        return f"{self.title} ({self.get_mode_display()})"


class ProposalVersion(models.Model):
    INPUT_TYPE_CHOICES = [
        ("pitch", "一句话创意"),
        ("gdd", "详细策划案"),
    ]

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="versions")
    candidate_name = models.CharField(max_length=120, default="主方案")
    version_number = models.PositiveIntegerField(default=1)
    input_type = models.CharField(max_length=20, choices=INPUT_TYPE_CHOICES, default="gdd")
    raw_content = models.TextField()
    anchored_sections = models.JSONField(default=list)
    clarification_qa = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["candidate_name", "-version_number"]
        verbose_name = "方案版本"
        verbose_name_plural = "方案版本"

    def __str__(self) -> str:
        return f"{self.project.title} · {self.candidate_name} v{self.version_number}"

    @property
    def section_count(self) -> int:
        return len(self.anchored_sections or [])
