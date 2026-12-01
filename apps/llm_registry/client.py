import base64
import json
import os
from dataclasses import dataclass
from typing import Any, Dict, Optional
from django.conf import settings
from langchain_openai import ChatOpenAI
from .models import LLMProfile, UserLLMProfile


@dataclass
class EphemeralLLMProfile:
    """请求级浏览器 BYOK 临时配置：仅存活于单次请求的内存中，绝不落库、绝不记录日志。"""

    name: str
    base_url: str
    model_name: str
    api_key: str
    provider: str = "openai_compatible"
    temperature: float = 0.2
    max_tokens: int = 4096
    supports_json_schema: bool = False
    default_role: str = ""
    source_tag: str = "byok"

    @property
    def is_live_ready(self) -> bool:
        return bool(self.base_url and self.model_name and (self.api_key or self.provider == "vllm_local"))

    def resolve_api_key(self) -> str:
        return self.api_key or "EMPTY"


def _normalize_base_url(url: str) -> str:
    cleaned = (url or "").strip().rstrip("/")
    if not cleaned:
        return ""
    if not cleaned.startswith(("http://", "https://")):
        return ""
    if not cleaned.endswith("/v1") and "/v1/" not in cleaned and "compatible-mode" not in cleaned:
        cleaned = cleaned + "/v1"
    return cleaned


def parse_byok_header(request: Any) -> Dict[str, EphemeralLLMProfile]:
    """解析前端通过 X-GH-BYOK-Config 透传的浏览器本地 BYOK 配置（支持 base64 JSON）。"""
    raw_header = request.headers.get("X-GH-BYOK-Config", "").strip()
    if not raw_header:
        return {}
    try:
        try:
            decoded = base64.b64decode(raw_header).decode("utf-8")
            payload = json.loads(decoded)
        except Exception:
            payload = json.loads(raw_header)
    except Exception:
        return {}

    if not isinstance(payload, dict) or not payload.get("enabled"):
        return {}

    result: Dict[str, EphemeralLLMProfile] = {}

    def _build_entry(cfg: Dict[str, Any], role: str, default_temp: float) -> Optional[EphemeralLLMProfile]:
        if not isinstance(cfg, dict):
            return None
        base_url = _normalize_base_url(str(cfg.get("base_url") or ""))
        model_name = str(cfg.get("model_name") or "").strip()[:120]
        api_key = str(cfg.get("api_key") or "").strip()
        if not base_url or not model_name or not api_key:
            return None
        return EphemeralLLMProfile(
            name=f"BYOK ({model_name})",
            base_url=base_url,
            model_name=model_name,
            api_key=api_key,
            temperature=float(cfg.get("temperature", default_temp)),
            max_tokens=int(cfg.get("max_tokens", 4096)),
            supports_json_schema=bool(cfg.get("supports_json_schema", False)),
            default_role=role,
            source_tag="byok",
        )

    # Support primary (gameplay + clarifier) and optional secondary (feasibility + synthesizer)
    primary = _build_entry(payload.get("primary") or payload, "gameplay", 0.25)
    secondary = _build_entry(payload.get("secondary") or {}, "feasibility", 0.15)

    if primary:
        result["gameplay"] = primary
        result["clarifier"] = EphemeralLLMProfile(**{**primary.__dict__, "default_role": "clarifier", "temperature": 0.2})
        result["feasibility"] = secondary or EphemeralLLMProfile(
            **{**primary.__dict__, "default_role": "feasibility", "temperature": 0.15}
        )
        result["synthesizer"] = (
            EphemeralLLMProfile(**{**secondary.__dict__, "default_role": "synthesizer", "temperature": 0.2})
            if secondary
            else EphemeralLLMProfile(**{**primary.__dict__, "default_role": "synthesizer", "temperature": 0.2})
        )
    elif secondary:
        for role, temp in [("clarifier", 0.2), ("gameplay", 0.25), ("feasibility", 0.15), ("synthesizer", 0.2)]:
            result[role] = EphemeralLLMProfile(**{**secondary.__dict__, "default_role": role, "temperature": temp})

    return result


def ensure_default_profiles() -> None:
    """根据当前环境变量自动初始化默认模型配置，开箱即用。"""
    defaults = []

    # 1. Local DGX Spark vLLM if configured
    vllm_url = os.environ.get("LOCAL_VLLM_BASE_URL", "").strip()
    vllm_model = os.environ.get("LOCAL_VLLM_MODEL", "qwen-reviewer").strip()
    if vllm_url:
        for role, suffix, temp in [
            ("gameplay", "Gameplay", 0.25),
            ("feasibility", "Feasibility", 0.15),
            ("synthesizer", "Synthesizer", 0.2),
            ("clarifier", "Clarifier", 0.2),
        ]:
            defaults.append(
                {
                    "name": f"DGX Spark vLLM ({suffix})",
                    "provider": "vllm_local",
                    "base_url": vllm_url,
                    "api_key_env": "LOCAL_VLLM_API_KEY",
                    "model_name": vllm_model,
                    "temperature": temp,
                    "max_tokens": 4096,
                    "supports_json_schema": True,
                    "default_role": role,
                    "is_active": True,
                }
            )

    # 2. Cloud API profiles (ModelScope / OpenAI-Next / DeepSeek / DashScope Qwen)
    ms_base = os.environ.get("MODELSCOPE_BASE_URL") or os.environ.get(
        "LLM_BASE_URL", "https://api-inference.modelscope.cn/v1"
    )
    ms_model = os.environ.get("MODELSCOPE_MODEL") or os.environ.get(
        "LLM_MODEL", "Qwen/Qwen3.8-27B"
    )
    oa_base = os.environ.get("OPENAI_BASE_URL", "https://api.openai-next.com/v1").rstrip("/")
    if not oa_base.endswith("/v1"):
        oa_base = oa_base + "/v1"
    oa_model = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")

    defaults.extend(
        [
            {
                "name": "ModelScope Qwen (玩法视角默认)",
                "provider": "openai_compatible",
                "base_url": ms_base,
                "api_key_env": "MODELSCOPE_API_KEY",
                "model_name": ms_model,
                "temperature": 0.25,
                "max_tokens": 4096,
                "supports_json_schema": False,
                "default_role": "gameplay",
                "is_active": True,
                "_sync_env": True,
            },
            {
                "name": "ModelScope Qwen (澄清助手默认)",
                "provider": "openai_compatible",
                "base_url": ms_base,
                "api_key_env": "MODELSCOPE_API_KEY",
                "model_name": ms_model,
                "temperature": 0.2,
                "max_tokens": 2048,
                "supports_json_schema": False,
                "default_role": "clarifier",
                "is_active": True,
                "_sync_env": True,
            },
            {
                "name": "OpenAI Next (可行性视角默认)",
                "provider": "openai_compatible",
                "base_url": oa_base,
                "api_key_env": "OPENAI_API_KEY",
                "model_name": oa_model,
                "temperature": 0.15,
                "max_tokens": 4096,
                "supports_json_schema": True,
                "default_role": "feasibility",
                "is_active": True,
                "_sync_env": True,
            },
            {
                "name": "OpenAI Next (裁判汇总与复评默认)",
                "provider": "openai_compatible",
                "base_url": oa_base,
                "api_key_env": "OPENAI_API_KEY",
                "model_name": oa_model,
                "temperature": 0.2,
                "max_tokens": 4096,
                "supports_json_schema": True,
                "default_role": "synthesizer",
                "is_active": True,
                "_sync_env": True,
            },
            {
                "name": "DeepSeek Chat (备选玩法)",
                "provider": "openai_compatible",
                "base_url": os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1"),
                "api_key_env": "DEEPSEEK_API_KEY",
                "model_name": os.environ.get("DEEPSEEK_MODEL", "deepseek-chat"),
                "temperature": 0.25,
                "max_tokens": 4096,
                "supports_json_schema": False,
                "default_role": "gameplay",
                "is_active": True,
            },
            {
                "name": "Qwen Plus DashScope (备选可行性)",
                "provider": "openai_compatible",
                "base_url": os.environ.get(
                    "DASHSCOPE_BASE_URL",
                    "https://dashscope.aliyuncs.com/compatible-mode/v1",
                ),
                "api_key_env": "DASHSCOPE_API_KEY",
                "model_name": os.environ.get("DASHSCOPE_MODEL", "qwen-plus"),
                "temperature": 0.15,
                "max_tokens": 4096,
                "supports_json_schema": True,
                "default_role": "feasibility",
                "is_active": True,
            },
            # 3. Built-in Simulator Profiles (used automatically when no API key is configured)
            {
                "name": "GameHelper 内置演示引擎 · 玩法模型",
                "provider": "demo_simulator",
                "base_url": "http://localhost/simulator/gameplay",
                "api_key_env": "",
                "model_name": "sim-gameplay-v1",
                "temperature": 0.2,
                "max_tokens": 4096,
                "supports_json_schema": True,
                "default_role": "gameplay",
                "is_active": True,
            },
            {
                "name": "GameHelper 内置演示引擎 · 可行性模型",
                "provider": "demo_simulator",
                "base_url": "http://localhost/simulator/feasibility",
                "api_key_env": "",
                "model_name": "sim-feasibility-v1",
                "temperature": 0.15,
                "max_tokens": 4096,
                "supports_json_schema": True,
                "default_role": "feasibility",
                "is_active": True,
            },
            {
                "name": "GameHelper 内置演示引擎 · 裁判汇总",
                "provider": "demo_simulator",
                "base_url": "http://localhost/simulator/synthesizer",
                "api_key_env": "",
                "model_name": "sim-synthesizer-v1",
                "temperature": 0.2,
                "max_tokens": 4096,
                "supports_json_schema": True,
                "default_role": "synthesizer",
                "is_active": True,
            },
        ]
    )

    for cfg in defaults:
        sync_env = cfg.pop("_sync_env", False)
        if sync_env:
            LLMProfile.objects.update_or_create(
                name=cfg["name"],
                defaults={
                    "provider": cfg["provider"],
                    "base_url": cfg["base_url"],
                    "api_key_env": cfg["api_key_env"],
                    "model_name": cfg["model_name"],
                    "temperature": cfg["temperature"],
                    "max_tokens": cfg["max_tokens"],
                    "supports_json_schema": cfg["supports_json_schema"],
                    "default_role": cfg["default_role"],
                    "is_active": cfg["is_active"],
                },
            )
        else:
            LLMProfile.objects.get_or_create(name=cfg["name"], defaults=cfg)

    # Clean up legacy default profile names if superseded by ModelScope / OpenAI Next
    LLMProfile.objects.filter(
        name__in=["OpenAI GPT-4o-mini (通用裁判)", "DeepSeek Chat (玩法视角默认)", "Qwen Plus (可行性视角默认)"]
    ).update(is_active=False)


def resolve_profile_for_role(
    role: str,
    requested_id: Optional[int] = None,
    user: Any = None,
    user_profile_id: Optional[int] = None,
    byok_map: Optional[Dict[str, EphemeralLLMProfile]] = None,
) -> Any:
    """按优先级解析某评审角色使用的推理配置：
    1. 浏览器请求级 BYOK 透传配置（最高优先，零落库）；
    2. 登录用户显式指定的私有云端加密 UserLLMProfile；
    3. 登录用户已激活的同角色/通用私有 UserLLMProfile；
    4. 显式指定的系统级 LLMProfile；
    5. 系统默认可用配置（本地 DGX Spark vLLM -> 魔搭/OpenAI Next 云端 -> 演示模拟器）。
    """
    ensure_default_profiles()

    # 1. Request-level browser BYOK
    if byok_map and role in byok_map and byok_map[role].is_live_ready:
        return byok_map[role]

    force_demo = getattr(settings, "GAMEHELPER_FORCE_DEMO_SIMULATOR", False)

    # 2 & 3. Logged-in user's encrypted cloud vault
    if not force_demo and user is not None and getattr(user, "is_authenticated", False):
        if user_profile_id:
            explicit_user_prof = UserLLMProfile.objects.filter(
                id=user_profile_id, owner=user, is_active=True
            ).first()
            if explicit_user_prof and explicit_user_prof.is_live_ready:
                return explicit_user_prof

        user_profs = [p for p in UserLLMProfile.objects.filter(owner=user, is_active=True) if p.is_live_ready]
        matched_user = [p for p in user_profs if p.default_role == role]
        if matched_user:
            return matched_user[0]
        if user_profs:
            return user_profs[0]

    # 4. Explicit system profile
    if requested_id:
        explicit = LLMProfile.objects.filter(id=requested_id, is_active=True).first()
        if explicit:
            return explicit

    active_profiles = list(LLMProfile.objects.filter(is_active=True))

    if not force_demo:
        live_role_vllm = [
            p for p in active_profiles
            if p.provider == "vllm_local" and p.default_role == role and p.is_live_ready
        ]
        if live_role_vllm:
            return live_role_vllm[0]

        live_role_cloud = [
            p for p in active_profiles
            if p.provider == "openai_compatible" and p.default_role == role and p.is_live_ready
        ]
        if live_role_cloud:
            return live_role_cloud[0]

        any_live = [p for p in active_profiles if p.is_live_ready]
        if any_live:
            return any_live[0]

    sim_role = [
        p for p in active_profiles
        if p.provider == "demo_simulator" and p.default_role == role
    ]
    if sim_role:
        return sim_role[0]

    sim_any = [p for p in active_profiles if p.provider == "demo_simulator"]
    if sim_any:
        return sim_any[0]

    return active_profiles[0]


def has_any_live_llm() -> bool:
    """检查当前环境是否至少配置了一个可用的真实推理模型（云端或本地 vLLM）。"""
    if getattr(settings, "GAMEHELPER_FORCE_DEMO_SIMULATOR", False):
        return False
    ensure_default_profiles()
    return any(p.is_live_ready for p in LLMProfile.objects.filter(is_active=True))


def build_llm(profile: LLMProfile) -> ChatOpenAI:
    """LangChain ChatOpenAI 统一工厂，无缝兼容云端 OpenAI 协议（含魔搭 / OpenAI Next）与本地 DGX Spark vLLM。"""
    extra_kwargs = {}
    if "modelscope.cn" in (profile.base_url or "") and "qwen3" in (profile.model_name or "").lower():
        extra_kwargs["extra_body"] = {"enable_thinking": False}
    return ChatOpenAI(
        base_url=profile.base_url,
        api_key=profile.resolve_api_key(),
        model=profile.model_name,
        temperature=profile.temperature,
        max_tokens=profile.max_tokens,
        timeout=120,
        max_retries=2,
        **extra_kwargs,
    )
