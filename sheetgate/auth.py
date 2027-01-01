"""口令哈希与会话管理。"""
import hashlib
import hmac
import os
import secrets

from db import now

PBKDF2_ITERATIONS = 150_000
SESSION_TTL = 7 * 24 * 3600  # 7 天


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, iters, salt_hex, hash_hex = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(iters)
        )
        return hmac.compare_digest(dk.hex(), hash_hex)
    except Exception:
        return False


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_session(conn, user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    ts = now()
    conn.execute(
        "INSERT INTO sessions(token_hash, user_id, created_at, expires_at) VALUES (?,?,?,?)",
        (_token_hash(token), user_id, ts, ts + SESSION_TTL),
    )
    conn.commit()
    return token


def delete_session(conn, token: str) -> None:
    conn.execute("DELETE FROM sessions WHERE token_hash=?", (_token_hash(token),))
    conn.commit()


def delete_other_sessions(conn, user_id: int, keep_token: str | None) -> None:
    if keep_token:
        conn.execute(
            "DELETE FROM sessions WHERE user_id=? AND token_hash<>?",
            (user_id, _token_hash(keep_token)),
        )
    else:
        conn.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
    conn.commit()


def get_user_by_token(conn, token: str | None):
    if not token:
        return None
    row = conn.execute(
        """
        SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id
        WHERE s.token_hash=? AND s.expires_at > ?
        """,
        (_token_hash(token), now()),
    ).fetchone()
    if row is None:
        return None
    if row["disabled"]:
        return None
    return row


def validate_password(password) -> str | None:
    """返回错误消息；合法返回 None。"""
    if not isinstance(password, str):
        return "密码格式不正确"
    if len(password) < 6:
        return "密码至少需要 6 位"
    if len(password) > 128:
        return "密码不能超过 128 位"
    return None


def validate_username(username) -> str | None:
    if not isinstance(username, str):
        return "用户名格式不正确"
    username = username.strip()
    if not (2 <= len(username) <= 32):
        return "用户名长度需为 2–32 个字符"
    for ch in username:
        if ch.isspace() or ch in "/\\'\"<>&":
            return "用户名不能包含空格或特殊字符"
    return None
