"""BMC 凭据加密。

注意：这是 **MVP 占位实现**（基于密钥流的可逆混淆），仅用于让骨架零依赖可跑。
生产环境必须替换为 KMS / Fernet / DPAPI 等方案，并配套密钥轮换。
"""

from __future__ import annotations

import base64
import hashlib

from .config import SECRET_KEY

_KEY = hashlib.sha256(SECRET_KEY.encode("utf-8")).digest()


def _xor(data: bytes) -> bytes:
    return bytes(b ^ _KEY[i % len(_KEY)] for i, b in enumerate(data))


def encrypt(plain: str) -> str:
    if not plain:
        return ""
    return base64.urlsafe_b64encode(_xor(plain.encode("utf-8"))).decode("ascii")


def decrypt(token: str) -> str:
    if not token:
        return ""
    try:
        return _xor(base64.urlsafe_b64decode(token.encode("ascii"))).decode("utf-8")
    except Exception:
        return ""
