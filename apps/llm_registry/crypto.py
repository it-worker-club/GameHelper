"""用户个人 API Key 服务端对称加密工具（基于 Fernet AES-128-CBC + HMAC-SHA256）。"""
import base64
import hashlib
import os
from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings


def _get_fernet() -> Fernet:
    raw_secret = (
        os.environ.get("GAMEHELPER_KEY_ENCRYPTION_SECRET")
        or getattr(settings, "SECRET_KEY", "gamehelper-fallback-secret")
    )
    digest = hashlib.sha256(raw_secret.encode("utf-8")).digest()
    fernet_key = base64.urlsafe_b64encode(digest)
    return Fernet(fernet_key)


def encrypt_secret(plaintext: str) -> str:
    cleaned = (plaintext or "").strip()
    if not cleaned:
        return ""
    return _get_fernet().encrypt(cleaned.encode("utf-8")).decode("ascii")


def decrypt_secret(ciphertext: str) -> str:
    cleaned = (ciphertext or "").strip()
    if not cleaned:
        return ""
    try:
        return _get_fernet().decrypt(cleaned.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError):
        return ""


def mask_secret(plaintext: str) -> str:
    cleaned = (plaintext or "").strip()
    if not cleaned:
        return ""
    if len(cleaned) <= 8:
        return cleaned[:2] + "****"
    return f"{cleaned[:4]}****{cleaned[-4:]}"
