from django.contrib import admin
from .models import ReviewRun


@admin.register(ReviewRun)
class ReviewRunAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "project",
        "status",
        "eval_tag",
        "gameplay_model",
        "feasibility_model",
        "latency_ms",
        "created_at",
    )
    list_filter = ("status", "eval_tag")
    search_fields = ("project__title", "error_message")
    readonly_fields = ("created_at",)
