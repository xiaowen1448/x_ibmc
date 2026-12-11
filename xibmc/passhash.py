"""glibc SHA-512 crypt（``$6$``）的纯 Python 实现。

为什么不用 ``crypt`` 模块：Python 3.13 已将其移除；``passlib`` 虽在本机可用，
但属于未声明依赖，不引入。算法按 Drepper 的 ``SHA-crypt.txt`` 实现，
并与 ``openssl passwd -6`` / ``passlib.hash.sha512_crypt`` 交叉验证一致。

用途：kickstart 的 ``rootpw --iscrypted``、preseed 的 ``passwd/*-crypted``、
Ubuntu autoinstall 的 ``password: $6$...``。
旧实现是 ``sha512(salt+password).hexdigest()``，**不是 crypt 格式**，
写进应答文件后与明文不匹配，装机完成后登不进去。
"""

from __future__ import annotations

import hashlib
import secrets

# crypt 的 base64 字母表（与标准 base64 不同）
_B64 = "./0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
_SALT_LEN = 16
_ROUNDS = 5000

# 64 字节摘要 → 86 字符输出前的字节置换表
_512_TRANSPOSE = (
    42, 21, 0, 1, 43, 22, 23, 2, 44, 45, 24, 3, 4, 46, 25, 26,
    5, 47, 48, 27, 6, 7, 49, 28, 29, 8, 50, 51, 30, 9, 10, 52,
    31, 32, 11, 53, 54, 33, 12, 13, 55, 34, 35, 14, 56, 57, 36, 15,
    16, 58, 37, 38, 17, 59, 60, 39, 18, 19, 61, 40, 41, 20, 62, 63,
)

# 超过这个长度的密码改用线性内存路径（避免 O(n²) 内存把进程拖垮）
_FAST_PWD_LIMIT = 96


def generate_salt(length: int = _SALT_LEN) -> str:
    """生成 crypt 合法盐值。"""
    return "".join(secrets.choice(_B64) for _ in range(max(4, int(length))))


def _repeat_to(data: bytes, size: int) -> bytes:
    """把 data 重复/截断到恰好 size 字节。"""
    if size <= 0:
        return b""
    return (data * (size // len(data) + 1))[:size]


def _encode(digest: bytes) -> str:
    """置换 + 小端 base64，产出 86 字符。"""
    tmp = bytes(digest[off] for off in _512_TRANSPOSE)
    out: list[str] = []
    for i in range(0, 63, 3):
        v1, v2, v3 = tmp[i], tmp[i + 1], tmp[i + 2]
        out.append(_B64[v1 & 0x3F])
        out.append(_B64[((v2 & 0x0F) << 2) | (v1 >> 6)])
        out.append(_B64[((v3 & 0x03) << 4) | (v2 >> 4)])
        out.append(_B64[v3 >> 2])
    v1 = tmp[63]
    out.append(_B64[v1 & 0x3F])
    out.append(_B64[v1 >> 6])
    return "".join(out)


def sha512_crypt(password: str, salt: str = "", rounds: int = _ROUNDS) -> str:
    """计算 ``$6$salt$hash``；salt 为空时随机生成。"""
    pw = (password or "").encode("utf-8")
    pw_len = len(pw)
    if pw_len > 4096:
        raise ValueError("密码过长（上限 4096 字节）")

    salt = "".join(c for c in (salt or "") if c in _B64)[:_SALT_LEN] or generate_salt()
    salt_b = salt.encode("ascii")
    salt_len = len(salt_b)

    # ---- 摘要 B：SHA512(pw + salt + pw) ----
    db = hashlib.sha512(pw + salt_b + pw).digest()

    # ---- 摘要 A ----
    ctx = hashlib.sha512(pw + salt_b)
    ctx.update(_repeat_to(db, pw_len))
    bits = pw_len
    while bits:
        ctx.update(db if (bits & 1) else pw)
        bits >>= 1
    da = ctx.digest()

    # ---- P 序列（长度 = 密码长度）----
    if pw_len < _FAST_PWD_LIMIT:
        dp = _repeat_to(hashlib.sha512(pw * pw_len).digest(), pw_len)
    else:
        # 长密码走线性内存路径：反复追加密码后取摘要
        tmp = hashlib.sha512()
        for _ in range(pw_len - 1):
            tmp.update(pw)
        tmp.update(pw)
        dp = _repeat_to(tmp.digest(), pw_len)

    # ---- S 序列（长度 = 盐长度）----
    ds = hashlib.sha512(salt_b * (16 + da[0])).digest()[:salt_len]

    # ---- 5000 轮搅拌 ----
    dc = da
    for i in range(rounds):
        ctx = hashlib.sha512(dp if (i & 1) else dc)
        if i % 3:
            ctx.update(ds)
        if i % 7:
            ctx.update(dp)
        ctx.update(dc if (i & 1) else dp)
        dc = ctx.digest()

    return f"$6${salt}${_encode(dc)}"


def hash_password(password: str) -> str:
    """生成带随机盐的密码哈希（应答文件入口）。"""
    return sha512_crypt(password)
