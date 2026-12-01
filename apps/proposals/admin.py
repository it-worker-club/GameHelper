from django.contrib import admin
from .models import Project, ProposalVersion


class ProposalVersionInline(admin.TabularInline):
    model = ProposalVersion
    extra = 0
    readonly_fields = ("created_at",)
    fields = ("candidate_name", "version_number", "input_type", "created_at")


@admin.register(Project)
class ProjectAdmin(admin.ModelAdmin):
    list_display = ("title", "mode", "team_size", "dev_days", "target_platform", "demo_slug", "created_at")
    list_filter = ("mode", "target_platform")
    search_fields = ("title", "extra_constraints", "demo_slug")
    inlines = [ProposalVersionInline]


@admin.register(ProposalVersion)
class ProposalVersionAdmin(admin.ModelAdmin):
    list_display = ("project", "candidate_name", "version_number", "input_type", "section_count", "created_at")
    list_filter = ("input_type",)
    search_fields = ("project__title", "candidate_name", "raw_content")
