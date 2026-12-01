from django.contrib import admin
from .models import LLMProfile, UserLLMProfile


@admin.register(LLMProfile)
class LLMProfileAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "provider",
        "model_name",
        "default_role",
        "supports_json_schema",
        "is_active",
        "live_status",
    )
    list_filter = ("provider", "default_role", "is_active", "supports_json_schema")
    search_fields = ("name", "model_name", "base_url", "api_key_env")

    @admin.display(boolean=True, description="真实推理就绪")
    def live_status(self, obj: LLMProfile) -> bool:
        return obj.is_live_ready


@admin.register(UserLLMProfile)
class UserLLMProfileAdmin(admin.ModelAdmin):
    list_display = (
        "owner",
        "name",
        "default_role",
        "model_name",
        "masked_api_key",
        "is_active",
        "updated_at",
    )
    list_filter = ("provider", "default_role", "is_active")
    search_fields = ("owner__username", "name", "model_name")
    exclude = ("encrypted_api_key",)
