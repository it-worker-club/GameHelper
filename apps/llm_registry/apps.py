from django.apps import AppConfig


class LlmRegistryConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.llm_registry"
    verbose_name = "模型配置注册表"
