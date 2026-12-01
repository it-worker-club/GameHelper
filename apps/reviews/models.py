from django.db import models
from apps.llm_registry.models import LLMProfile
from apps.proposals.models import Project, ProposalVersion


class ReviewRun(models.Model):
    STATUS_CHOICES = [
        ("pending", "排队中"),
        ("clarifying", "待澄清"),
        ("running", "并行评审中"),
        ("synthesizing", "汇总中"),
        ("completed", "已完成"),
        ("failed", "失败"),
    ]

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="review_runs")
    proposal_versions = models.ManyToManyField(ProposalVersion, related_name="review_runs")
    previous_run = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="follow_up_runs",
    )

    eval_tag = models.CharField(max_length=50, default="multi_model")
    gameplay_model = models.ForeignKey(
        LLMProfile, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    feasibility_model = models.ForeignKey(
        LLMProfile, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    synthesizer_model = models.ForeignKey(
        LLMProfile, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending")
    progress_log = models.JSONField(default=list, blank=True)
    raw_role_outputs = models.JSONField(default=dict, blank=True)
    final_report = models.JSONField(default=dict, blank=True)
    re_review_diff = models.JSONField(default=dict, blank=True)
    citation_stats = models.JSONField(default=dict, blank=True)

    latency_ms = models.IntegerField(default=0)
    token_usage = models.JSONField(default=dict, blank=True)
    error_message = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "评审任务"
        verbose_name_plural = "评审任务"

    def __str__(self) -> str:
        return f"Run #{self.id} · {self.project.title} [{self.status}]"

    @property
    def is_simulated(self) -> bool:
        for prof in (self.gameplay_model, self.feasibility_model, self.synthesizer_model):
            if prof and prof.provider == "demo_simulator":
                return True
        return False
