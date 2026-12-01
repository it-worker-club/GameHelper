import os
from django.conf import settings
from django.db import models
from .crypto import decrypt_secret, encrypt_secret, mask_secret


class LLMProfile(models.Model):
    """统一的模型配置，兼容云端 OpenAI 协议、本地 DGX Spark vLLM 与演示模拟模式。"""

    PROVIDER_CHOICES = [
        ("openai_compatible", "云端 OpenAI 兼容 API"),
        ("vllm_local", "DGX Spark 本地 vLLM"),
        ("demo_simulator", "内置演示模拟器 (零 Key 体验)"),
    ]

    ROLE_CHOICES = [
        ("clarifier", "澄清助手"),
        ("gameplay", "核心玩法评审"),
        ("feasibility", "制作可行性评审"),
        ("synthesizer", "裁判汇总与复评"),
    ]

    name = models.CharField(max_length=100, unique=True)
    provider = models.CharField(max_length=50, choices=PROVIDER_CHOICES, default="openai_compatible")
    base_url = models.URLField(blank=True, default="https://api.openai.com/v1")
    api_key_env = models.CharField(
        max_length=100,
        blank=True,
        default="OPENAI_API_KEY",
        help_text="环境变量名，避免明文落库",
    )
    model_name = models.CharField(max_length=120)
    temperature = models.FloatField(default=0.2)
    max_tokens = models.IntegerField(default=4096)
    supports_json_schema = models.BooleanField(default=True)
    default_role = models.CharField(max_length=20, choices=ROLE_CHOICES, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-is_active", "default_role", "name"]
        verbose_name = "LLM 模型配置"
        verbose_name_plural = "LLM 模型配置"

    def __str__(self) -> str:
        return f"{self.name} ({self.model_name})"

    @property
    def is_live_ready(self) -> bool:
        """返回该配置是否已具备发起真实推理调用的条件。"""
        if not self.is_active:
            return False
        if self.provider == "demo_simulator":
            return False
        if self.provider == "vllm_local":
            return bool(self.base_url and not self.base_url.startswith("http://vllm-unconfigured"))
        if not self.api_key_env:
            return False
        val = os.environ.get(self.api_key_env, "").strip()
        return bool(val and val.upper() not in ("YOUR_API_KEY", "REPLACE_ME"))

    def resolve_api_key(self) -> str:
        if self.provider == "vllm_local":
            return os.environ.get(self.api_key_env or "LOCAL_VLLM_API_KEY", "EMPTY") or "EMPTY"
        return os.environ.get(self.api_key_env, "EMPTY")


class UserLLMProfile(models.Model):
    """登录用户的私有云端模型配置（API Key 使用 Fernet 加密落库，仅展示脱敏后缀）。"""

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="llm_profiles",
    )
    name = models.CharField(max_length=100)
    provider = models.CharField(
        max_length=50,
        choices=[
            ("openai_compatible", "云端 OpenAI 兼容 API"),
            ("vllm_local", "自建本地 vLLM"),
        ],
        default="openai_compatible",
    )
    base_url = models.URLField()
    model_name = models.CharField(max_length=120)
    encrypted_api_key = models.TextField(blank=True, default="")
    masked_api_key = models.CharField(max_length=40, blank=True, default="")
    temperature = models.FloatField(default=0.2)
    max_tokens = models.IntegerField(default=4096)
    supports_json_schema = models.BooleanField(default=False)
    default_role = models.CharField(max_length=20, choices=LLMProfile.ROLE_CHOICES, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-is_active", "default_role", "name"]
        unique_together = [("owner", "name")]
        verbose_name = "用户私有模型配置"
        verbose_name_plural = "用户私有模型配置"

    def __str__(self) -> str:
        return f"[{self.owner.username}] {self.name} ({self.model_name})"

    def set_api_key(self, raw_key: str) -> None:
        cleaned = (raw_key or "").strip()
        self.encrypted_api_key = encrypt_secret(cleaned)
        self.masked_api_key = mask_secret(cleaned)

    def resolve_api_key(self) -> str:
        if self.provider == "vllm_local" and not self.encrypted_api_key:
            return "EMPTY"
        return decrypt_secret(self.encrypted_api_key) or "EMPTY"

    @property
    def is_live_ready(self) -> bool:
        if not self.is_active:
            return False
        if self.provider == "vllm_local":
            return bool(self.base_url)
        return bool(self.encrypted_api_key)
