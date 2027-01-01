"""表格授权下载系统 · 单端口 WSGI 服务入口。

流程：管理员上传 Excel（浏览器端用 LuckyExcel 转成 Luckysheet 快照）→ 在线编辑并指定一列作为权限主键 →
给账号分配该列的具体值 → 普通用户登录后只能预览/下载匹配自己授权值的数据行（导出时保留原表样式/合并/公式）。
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
import sys
import threading
import time
import traceback
from datetime import datetime
from urllib.parse import unquote

import auth as auth_mod
import sheet_model
from db import data_dir, get_db, init_db, now
from web import ApiError, Request, Response, error_response, file_response, json_response, make_server

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")
SESSION_COOKIE = "sg_session"
ALL_VALUE = "*"
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_SNAPSHOT_BODY = sheet_model.MAX_SNAPSHOT_BYTES + 8 * 1024 * 1024

# 不含 snapshot_json（可能十几 MB）的轻量列，列表/门户/权限校验都只用这些列
DATASET_LIGHT_COLS = (
    "id, name, filename, sheet_name, sheet_id, header_row, key_column_name, "
    "columns_json, key_col, row_count, created_at"
)

STATIC_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".ico": "image/x-icon",
    ".json": "application/json; charset=utf-8",
    ".map": "application/json; charset=utf-8",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".ttf": "font/ttf",
    ".otf": "font/otf",
    ".eot": "application/vnd.ms-fontobject",
    ".txt": "text/plain; charset=utf-8",
}


# ============================================================
# 通用工具
# ============================================================
def json_dump(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def user_public(row) -> dict:
    return {
        "id": row["id"],
        "username": row["username"],
        "display_name": row["display_name"] or row["username"],
        "role": row["role"],
    }


def session_cookie(req: Request, token: str | None, clear: bool = False) -> str:
    https = (req.headers.get("x-forwarded-proto") or "").lower() == "https"
    parts = [f"{SESSION_COOKIE}={token if (token and not clear) else ''}", "Path=/", "HttpOnly", "SameSite=Lax"]
    parts.append("Max-Age=0" if clear else f"Max-Age={auth_mod.SESSION_TTL}")
    if https:
        parts.append("Secure")
    return "; ".join(parts)


def parse_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


def safe_filename_part(text: str, limit: int = 60) -> str:
    s = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", text or "").strip(" ._")
    return (s or "数据")[:limit]


# ============================================================
# 数据表读取辅助
# ============================================================
def get_dataset(conn, ds_id: int):
    """轻量读取（不含 snapshot_json）。"""
    return conn.execute(f"SELECT {DATASET_LIGHT_COLS} FROM datasets WHERE id=?", (ds_id,)).fetchone()


def get_dataset_with_snapshot(conn, ds_id: int):
    return conn.execute("SELECT * FROM datasets WHERE id=?", (ds_id,)).fetchone()


def key_column_of(row) -> str:
    cols = json.loads(row["columns_json"] or "[]")
    kc = row["key_col"]
    return row["key_column_name"] or (cols[kc] if 0 <= kc < len(cols) else "")


def dataset_summary(row, authorized_users: int | None = None) -> dict:
    cols = json.loads(row["columns_json"] or "[]")
    data = {
        "id": row["id"],
        "name": row["name"],
        "filename": row["filename"],
        "sheet_name": row["sheet_name"],
        "sheet_id": row["sheet_id"],
        "header_row": row["header_row"],
        "row_count": row["row_count"],
        "column_count": len(cols),
        "key_col": row["key_col"],
        "key_column": key_column_of(row),
        "created_at": row["created_at"],
    }
    if authorized_users is not None:
        data["authorized_users"] = authorized_users
    return data


def _load_snapshot(row) -> dict:
    try:
        snap = json.loads(row["snapshot_json"] or "")
    except (TypeError, ValueError):
        raise ApiError(500, "数据表内容损坏，无法读取")
    if not isinstance(snap, dict) or not isinstance(snap.get("sheets"), list) or not snap["sheets"]:
        raise ApiError(400, "该数据表没有可用的表格内容，请重新上传")
    return snap


def _normalize_snapshot(raw) -> dict:
    try:
        snap = sheet_model.normalize_snapshot(raw)
    except sheet_model.SnapshotError as e:
        raise ApiError(400, str(e))
    if sheet_model.snapshot_size(snap) > sheet_model.MAX_SNAPSHOT_BYTES:
        raise ApiError(400, f"表格内容过大（超过 {sheet_model.MAX_SNAPSHOT_BYTES // (1024 * 1024)}MB），请精简后再保存")
    return snap


def _replace_dataset_rows(conn, ds_id: int, table: dict) -> None:
    conn.execute("DELETE FROM dataset_rows WHERE dataset_id=?", (ds_id,))
    rows = table["rows"]
    if rows:
        conn.executemany(
            "INSERT INTO dataset_rows(dataset_id, row_index, key_value, data_json) VALUES (?,?,?,?)",
            [(ds_id, r["row"], r["key"], json_dump(r["display"])) for r in rows],
        )


def _row_display(data_json, ncols: int) -> list[str]:
    try:
        cells = json.loads(data_json)
    except (TypeError, ValueError):
        cells = []
    if not isinstance(cells, list):
        cells = []
    out = [str(c) if c is not None else "" for c in cells[:ncols]]
    if len(out) < ncols:
        out.extend([""] * (ncols - len(out)))
    return out


def _stale_permission_count(conn, ds_id: int) -> int:
    """授权里引用了权限列中已不存在的值的条目数（改单元格 / 换列名后可能出现）。"""
    valid = {r["key_value"] for r in conn.execute("SELECT DISTINCT key_value FROM dataset_rows WHERE dataset_id=?", (ds_id,))}
    stale = set()
    for r in conn.execute("SELECT DISTINCT key_value FROM permissions WHERE dataset_id=?", (ds_id,)):
        v = r["key_value"]
        if v != ALL_VALUE and v not in valid:
            stale.add(v)
    return len(stale)


# ============================================================
# 权限与数据访问
# ============================================================
def effective_perm(conn, user, dataset_id: int) -> dict:
    """当前用户对某张表的有效权限。管理员恒为全部数据。"""
    if user["role"] == "admin":
        return {"all": True, "values": []}
    rows = conn.execute(
        "SELECT key_value FROM permissions WHERE user_id=? AND dataset_id=?",
        (user["id"], dataset_id),
    ).fetchall()
    keys = [r["key_value"] for r in rows]
    if ALL_VALUE in keys:
        return {"all": True, "values": []}
    return {"all": False, "values": sorted(keys)}


def allowed_rows(conn, dataset_id: int, perm: dict) -> list:
    """按权限取出数据行（row_index, key_value, data_json 有序列表）。"""
    if perm["all"]:
        return conn.execute(
            "SELECT row_index, key_value, data_json FROM dataset_rows WHERE dataset_id=? ORDER BY row_index",
            (dataset_id,),
        ).fetchall()
    vals = perm["values"]
    if not vals:
        return []
    out = []
    for i in range(0, len(vals), 400):
        chunk = vals[i : i + 400]
        sql = "SELECT row_index, key_value, data_json FROM dataset_rows WHERE dataset_id=? AND key_value IN (%s) ORDER BY row_index" % ",".join("?" * len(chunk))
        out.extend(conn.execute(sql, [dataset_id, *chunk]).fetchall())
    out.sort(key=lambda r: r["row_index"])
    return out


def key_value_counts(conn, dataset_id: int) -> dict:
    rows = conn.execute(
        "SELECT key_value, COUNT(*) AS c FROM dataset_rows WHERE dataset_id=? GROUP BY key_value",
        (dataset_id,),
    ).fetchall()
    return {r["key_value"]: r["c"] for r in rows}


def log_download(conn, user, dataset, scope: str, row_count: int, fmt: str) -> None:
    conn.execute(
        "INSERT INTO downloads(user_id, username, dataset_id, dataset_name, scope, row_count, format, created_at) VALUES (?,?,?,?,?,?,?,?)",
        (user["id"], user["username"], dataset["id"], dataset["name"], scope[:300], row_count, fmt, now()),
    )
    conn.commit()


def scope_text(perm: dict) -> str:
    if perm["all"]:
        return "全部数据"
    labels = [sheet_model.value_label(v) for v in perm["values"]]
    text = "、".join(labels)
    return text if len(text) <= 80 else text[:79] + "…"


# ============================================================
# 操作日志（仅管理员可查看）
# ============================================================
AUDIT_LABELS = {
    "setup": "初始化系统",
    "login": "登录成功",
    "login_failed": "登录失败",
    "logout": "退出登录",
    "password_change": "修改密码",
    "dataset_create": "上传数据表",
    "dataset_update": "修改数据表",
    "dataset_save": "保存在线表格",
    "dataset_delete": "删除数据表",
    "user_create": "创建账号",
    "user_update": "修改账号",
    "user_delete": "删除账号",
    "data_download": "下载数据",
}


AUDIT_MAX_ROWS = 50_000  # 操作日志最多保留的条数，超出后自动裁剪最旧的记录


def _trusted_proxies() -> list[str]:
    """受信任的反向代理地址（IP 或 CIDR）。默认只信任本机回环地址上的代理（Nginx 与站点同机部署）。
    环境变量 TRUSTED_PROXIES 可覆盖，例如 "10.0.0.1,172.16.0.0/12"。"""
    raw = os.environ.get("TRUSTED_PROXIES")
    if raw is None:
        return ["127.0.0.1", "::1"]
    return [p.strip() for p in raw.split(",") if p.strip()]


def _ip_in(ip: str, entries: list[str]) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    for entry in entries:
        try:
            if "/" in entry:
                if addr in ipaddress.ip_network(entry, strict=False):
                    return True
            elif addr == ipaddress.ip_address(entry):
                return True
        except ValueError:
            continue
    return False


def client_ip(req: Request) -> str:
    """客户端 IP：只有直连方是受信任的代理时才采用代理头（X-Real-IP / X-Forwarded-For 最后一段），
    否则一律用 REMOTE_ADDR，避免客户端伪造 X-Forwarded-For 污染审计日志。"""
    remote = str(req.environ.get("REMOTE_ADDR") or "").strip()
    if remote and _ip_in(remote, _trusted_proxies()):
        real = str(req.headers.get("x-real-ip") or "").strip()
        if real:
            return real[:64]
        xff = [p.strip() for p in (req.headers.get("x-forwarded-for") or "").split(",") if p.strip()]
        if xff:
            return xff[-1][:64]
    return remote[:64]


def _prune_audit(conn) -> None:
    """只保留最近 AUDIT_MAX_ROWS 条操作日志，防止日志表无限增长。"""
    row = conn.execute("SELECT MAX(id) AS m FROM audit_logs").fetchone()
    top = row["m"] if row is not None else None
    if top and top > AUDIT_MAX_ROWS:
        conn.execute("DELETE FROM audit_logs WHERE id <= ?", (top - AUDIT_MAX_ROWS,))
        conn.commit()


def write_audit(req: Request, action: str, target: str = "", detail: str = "", user=None, username: str = "") -> None:
    """写入一条操作日志。日志记录失败绝不影响业务主流程；不要在这里记录任何密码。

    注意：必须在本请求的业务事务提交之后调用（或传入已提交的 user/username），
    函数会复用 req.conn（当前不在事务中时），否则另开连接；不要在 `with conn:` 事务块内部调用。
    """
    u = user if user is not None else getattr(req, "user", None)
    params = (
        u["id"] if u is not None else None,
        str((u["username"] if u is not None else username) or "")[:64],
        str((u["display_name"] if u is not None else "") or "")[:64],
        str((u["role"] if u is not None else "") or "")[:16],
        str(action)[:48],
        AUDIT_LABELS.get(action, action)[:48],
        str(target or "")[:160],
        str(detail or "")[:600],
        client_ip(req),
        str(req.headers.get("user-agent") or "")[:200],
        now(),
    )
    conn = getattr(req, "conn", None)
    own = False
    try:
        if conn is None or conn.in_transaction:
            conn = get_db()
            own = True
        conn.execute(
            "INSERT INTO audit_logs(user_id, username, display_name, role, action, action_label, target, detail, ip, user_agent, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            params,
        )
        conn.commit()
        _prune_audit(conn)
    except Exception:
        traceback.print_exc()
    finally:
        if own and conn is not None:
            conn.close()


# 登录失败审计的按 IP 限速：未登录接口可能被刷，每个 IP 每分钟最多写这么多条失败日志
_LOGIN_AUDIT_PER_IP = 10
_login_audit_lock = threading.Lock()
_login_audit_seen: dict[str, list[float]] = {}


def audit_login_failed(req: Request, username: str, detail: str, user=None) -> None:
    ip = client_ip(req)
    now_ts = time.time()
    with _login_audit_lock:
        recent = [t for t in _login_audit_seen.get(ip, []) if t > now_ts - 60]
        if len(recent) >= _LOGIN_AUDIT_PER_IP:
            _login_audit_seen[ip] = recent
            return
        recent.append(now_ts)
        _login_audit_seen[ip] = recent
        if len(_login_audit_seen) > 2000:  # 防止随机 IP 把内存撑大
            cutoff = now_ts - 60
            for k in [k for k, v in _login_audit_seen.items() if not any(t > cutoff for t in v)]:
                _login_audit_seen.pop(k, None)
    write_audit(req, "login_failed", target=username, detail=detail, user=user, username=username)


def audit_username(raw) -> str:
    """登录失败时用于留痕的用户名。账号不存在时无法确认输入的是用户名还是误填的密码，
    只保留前 2 个字符并脱敏，避免把密码明文写进日志。"""
    text = re.sub(r"[\x00-\x1f\x7f]", "", str(raw or "")).strip()
    if not text:
        return ""
    return text[:2] + "***" if len(text) > 2 else "***"


def perms_brief(conn, perms: list[tuple[int, str]]) -> str:
    """把 (dataset_id, key_value) 授权列表转成简短文字，用于操作日志。"""
    if not perms:
        return "无授权"
    names = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM datasets").fetchall()}
    grouped: dict[int, list[str]] = {}
    for ds_id, kv in perms:
        grouped.setdefault(ds_id, []).append("全部数据" if kv == ALL_VALUE else sheet_model.value_label(kv))
    parts = []
    for ds_id, labels in grouped.items():
        parts.append(f"{names.get(ds_id, '数据表#' + str(ds_id))}：{'、'.join(labels[:6])}{' 等' if len(labels) > 6 else ''}")
    text = "；".join(parts)
    return text if len(text) <= 300 else text[:299] + "…"


# ============================================================
# 公开接口 / 会话
# ============================================================
def api_health(req: Request):
    return json_response({"ok": True})


def api_status(req: Request):
    count = req.conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"]
    user = auth_mod.get_user_by_token(req.conn, req.cookie(SESSION_COOKIE))
    return json_response(
        {
            "needs_setup": count == 0,
            "user": user_public(user) if user else None,
        }
    )


def api_setup(req: Request):
    d = req.json()
    username = str(d.get("username") or "admin").strip()
    password = d.get("password") or ""
    display_name = str(d.get("display_name") or "系统管理员").strip()[:40] or "系统管理员"
    err = auth_mod.validate_username(username) or auth_mod.validate_password(password)
    if err:
        raise ApiError(400, err)
    import sqlite3

    conn = req.conn
    if conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"] > 0:
        raise ApiError(403, "系统已完成初始化，请直接登录")
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO users(username, display_name, password_hash, role, created_at) VALUES (?,?,?,?,?)",
                (username, display_name, auth_mod.hash_password(password), "admin", now()),
            )
    except sqlite3.IntegrityError:
        raise ApiError(403, "系统已完成初始化，请直接登录")
    token = auth_mod.create_session(conn, cur.lastrowid)
    user = conn.execute("SELECT * FROM users WHERE id=?", (cur.lastrowid,)).fetchone()
    write_audit(req, "setup", target="系统初始化", detail=f"创建管理员账号「{username}」", user=user)
    return json_response({"user": user_public(user)}, headers={"Set-Cookie": session_cookie(req, token)})


_login_fail_lock = threading.Lock()
_login_fails: dict[str, list[float]] = {}
_login_blocked_notified: set[str] = set()


def _login_blocked(key: str) -> bool:
    cutoff = time.time() - 600
    with _login_fail_lock:
        recent = [t for t in _login_fails.get(key, []) if t > cutoff]
        if recent:
            _login_fails[key] = recent
        else:
            _login_fails.pop(key, None)
            _login_blocked_notified.discard(key)
        return len(recent) >= 5


def _record_login_fail(key: str) -> None:
    ts = time.time()
    with _login_fail_lock:
        _login_fails.setdefault(key, []).append(ts)
        if len(_login_fails) > 2000:  # 防止随机用户名把内存撑大：清掉已过期的键
            cutoff = ts - 600
            for k in [k for k, v in _login_fails.items() if not any(t > cutoff for t in v)]:
                _login_fails.pop(k, None)
                _login_blocked_notified.discard(k)


def _clear_login_fail(key: str) -> None:
    with _login_fail_lock:
        _login_fails.pop(key, None)
        _login_blocked_notified.discard(key)


def _mark_blocked_notified(key: str) -> bool:
    """同一个限流窗口内只记录一次「被限流」审计日志。"""
    with _login_fail_lock:
        if key in _login_blocked_notified:
            return False
        _login_blocked_notified.add(key)
        return True


def api_login(req: Request):
    d = req.json()
    username = str(d.get("username") or "").strip()
    password = d.get("password") or ""
    if not username or not password:
        raise ApiError(400, "请输入用户名和密码")
    key = username.lower()
    conn = req.conn
    if _login_blocked(key):
        if _mark_blocked_notified(key):
            known = conn.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
            if known is not None:
                audit_login_failed(req, known["username"], "密码错误次数过多，已临时限制登录", user=known)
            else:
                audit_login_failed(req, audit_username(username), "密码错误次数过多，已临时限制登录")
        raise ApiError(429, "密码错误次数过多，请 10 分钟后再试")
    row = conn.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
    if row is None or not isinstance(password, str) or not auth_mod.verify_password(password, row["password_hash"]):
        _record_login_fail(key)
        if row is None:
            audit_login_failed(req, audit_username(username), "用户名或密码错误（账号不存在）")
        else:
            audit_login_failed(req, row["username"], "用户名或密码错误（密码不正确）", user=row)
        raise ApiError(401, "用户名或密码错误")
    if row["disabled"]:
        write_audit(req, "login_failed", target=row["username"], detail="账号已停用，拒绝登录", user=row)
        raise ApiError(403, "该账号已停用，请联系管理员")
    _clear_login_fail(key)
    token = auth_mod.create_session(conn, row["id"])
    write_audit(req, "login", target=row["username"], detail="登录成功", user=row)
    return json_response({"user": user_public(row)}, headers={"Set-Cookie": session_cookie(req, token)})


def api_logout(req: Request):
    token = req.cookie(SESSION_COOKIE)
    if token:
        user = auth_mod.get_user_by_token(req.conn, token)
        auth_mod.delete_session(req.conn, token)
        if user is not None:
            write_audit(req, "logout", target=user["username"], detail="退出登录", user=user)
    return json_response({"ok": True}, headers={"Set-Cookie": session_cookie(req, None, clear=True)})


def api_me(req: Request):
    return json_response({"user": user_public(req.user)})


def api_change_password(req: Request):
    d = req.json()
    old = d.get("old_password") or ""
    new = d.get("new_password") or ""
    if not isinstance(old, str) or not auth_mod.verify_password(old, req.user["password_hash"]):
        raise ApiError(400, "原密码不正确")
    err = auth_mod.validate_password(new)
    if err:
        raise ApiError(400, err)
    if old == new:
        raise ApiError(400, "新密码不能与原密码相同")
    req.conn.execute("UPDATE users SET password_hash=? WHERE id=?", (auth_mod.hash_password(new), req.user["id"]))
    req.conn.commit()
    auth_mod.delete_other_sessions(req.conn, req.user["id"], keep_token=req.cookie(SESSION_COOKIE))
    write_audit(req, "password_change", target=req.user["username"], detail="修改本人登录密码，其他设备的登录会话已失效")
    return json_response({"ok": True})


# ============================================================
# 用户门户
# ============================================================
def api_portal_summary(req: Request):
    conn = req.conn
    user = req.user
    datasets = conn.execute(f"SELECT {DATASET_LIGHT_COLS} FROM datasets ORDER BY id DESC").fetchall()
    items = []
    for d in datasets:
        perm = effective_perm(conn, user, d["id"])
        if not (perm["all"] or perm["values"]):
            continue
        counts = key_value_counts(conn, d["id"])
        if perm["all"]:
            matched = d["row_count"]
        else:
            matched = sum(counts.get(v, 0) for v in perm["values"])
        cols = json.loads(d["columns_json"] or "[]")
        items.append(
            {
                "id": d["id"],
                "name": d["name"],
                "filename": d["filename"],
                "key_column": key_column_of(d),
                "all_data": perm["all"],
                "values": [{"value": v, "label": sheet_model.value_label(v), "count": counts.get(v, 0)} for v in perm["values"]],
                "matched_rows": matched,
                "total_rows": d["row_count"],
                "column_count": len(cols),
            }
        )
    return json_response({"user": user_public(user), "datasets": items})


def _require_row_access(req: Request, ds_id: int):
    dataset = get_dataset(req.conn, ds_id)
    if dataset is None:
        raise ApiError(404, "数据表不存在或已被删除")
    perm = effective_perm(req.conn, req.user, ds_id)
    if not (perm["all"] or perm["values"]):
        raise ApiError(403, "你没有该数据表的访问权限")
    return dataset, perm


def api_portal_rows(req: Request, ds_id: int):
    dataset, perm = _require_row_access(req, ds_id)
    rows = allowed_rows(req.conn, ds_id, perm)
    allowed_total = len(rows)
    columns = json.loads(dataset["columns_json"] or "[]")
    ncols = len(columns)
    search = (req.q("search") or "").strip().lower()
    rendered_all: list[list[str]] = []
    for r in rows:
        cells = _row_display(r["data_json"], ncols)
        if search and search not in " ".join(cells).lower():
            continue
        rendered_all.append(cells)
    total = len(rendered_all)
    page = parse_int(req.q("page"), 1, 1, 100000)
    page_size = parse_int(req.q("page_size", "20") or "20", 20, 1, 200)
    start = (page - 1) * page_size
    return json_response(
        {
            "id": dataset["id"],
            "name": dataset["name"],
            "columns": columns,
            "rows": rendered_all[start : start + page_size],
            "total": total,
            "allowed_total": allowed_total,
            "page": page,
            "page_size": page_size,
        }
    )


def api_portal_download(req: Request, ds_id: int):
    dataset, perm = _require_row_access(req, ds_id)
    conn = req.conn
    rows = allowed_rows(conn, ds_id, perm)
    columns = json.loads(dataset["columns_json"] or "[]")
    scope = scope_text(perm)
    fmt = (req.q("format") or "xlsx").strip().lower()
    day = datetime.fromtimestamp(now()).strftime("%Y%m%d")
    scope_part = safe_filename_part(scope, 40)
    if fmt == "xlsx":
        full = get_dataset_with_snapshot(conn, ds_id)
        if full is None:
            raise ApiError(404, "数据表不存在或已被删除")
        snap = _load_snapshot(full)
        allowed = {r["row_index"] for r in rows}
        try:
            data = sheet_model.export_workbook(
                snap,
                sheet_id=full["sheet_id"],
                header_row=full["header_row"],
                allowed_rows=allowed,
                include_formulas=True,
            )
        except sheet_model.SnapshotError as e:
            raise ApiError(400, str(e))
        filename = f"{safe_filename_part(dataset['name'])}_{scope_part}_{day}.xlsx"
        ctype = XLSX_MIME
    elif fmt == "csv":
        display = [_row_display(r["data_json"], len(columns)) for r in rows]
        data = sheet_model.build_csv_rows(columns, display)
        filename = f"{safe_filename_part(dataset['name'])}_{scope_part}_{day}.csv"
        ctype = "text/csv; charset=utf-8"
    else:
        raise ApiError(400, "不支持的导出格式")
    log_download(conn, req.user, dataset, scope, len(rows), fmt)
    write_audit(req, "data_download", target=f"数据表「{dataset['name']}」", detail=f"下载 {fmt.upper()} · 授权范围：{scope} · {len(rows)} 行")
    return file_response(data, filename, ctype)


# ============================================================
# 管理端：数据表（快照模型）
# ============================================================
def _stored_source_name(filename, fallback_name: str) -> str:
    raw = os.path.basename(str(filename or "").replace("\\", "/"))
    raw = re.sub(r"[\x00-\x1f]", "", raw).strip()
    if not raw:
        raw = fallback_name + ".xlsx"
    return raw[:160]


def api_admin_create_dataset(req: Request):
    conn = req.conn
    d = req.json(MAX_SNAPSHOT_BODY)
    name = str(d.get("name") or "").strip()
    if not (1 <= len(name) <= 80):
        raise ApiError(400, "请填写 1–80 个字符的数据表名称")
    snap = _normalize_snapshot(d.get("snapshot"))
    sheets = snap["sheets"]

    raw_sheet_id = d.get("sheet_id")
    sheet = None
    if raw_sheet_id is not None and str(raw_sheet_id).strip() != "":
        sheet = sheet_model.find_sheet(sheets, raw_sheet_id)
        if sheet is None:
            raise ApiError(400, "所选工作表不存在")
    if sheet is None:
        sheet = sheet_model.default_sheet(sheets)
    for i, s in enumerate(sheets):
        if "order" not in s or s.get("order") in (None, ""):
            s["order"] = i
        s["status"] = "1" if s is sheet else "0"

    key_name = str(d.get("key_column_name") or "").strip()
    if not key_name:
        raise ApiError(400, "请选择一列作为权限列（主键）")
    header_row = d.get("header_row")
    if not isinstance(header_row, int) or isinstance(header_row, bool) or header_row < 0:
        header_row = None
    try:
        table = sheet_model.derive_table(snap, sheet["index"], header_row=header_row, key_column_name=key_name)
    except LookupError:
        raise ApiError(400, "所选工作表不存在")
    except sheet_model.SnapshotError as e:
        raise ApiError(400, str(e))
    if key_name not in table["columns"]:
        raise ApiError(400, f"权限列「{key_name[:40]}」不存在，请重新选择")

    ts = now()
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO datasets(name, filename, sheet_name, sheet_id, header_row, key_column_name, snapshot_json, "
                "columns_json, col_formats_json, key_col, row_count, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    name,
                    _stored_source_name(d.get("filename"), name),
                    table["sheet_name"],
                    table["sheet_id"],
                    table["header_row"],
                    table["key_column_name"],
                    json_dump(snap),
                    json.dumps(table["columns"], ensure_ascii=False),
                    "[]",
                    table["key_col"],
                    len(table["rows"]),
                    ts,
                ),
            )
            ds_id = cur.lastrowid
            _replace_dataset_rows(conn, ds_id, table)
    except Exception:
        traceback.print_exc()
        raise ApiError(500, "保存数据表失败，请重试")
    row = get_dataset(conn, ds_id)
    write_audit(
        req,
        "dataset_create",
        target=f"数据表「{name}」",
        detail=f"共 {len(table['rows'])} 行 · 权限列：{table['key_column_name']} · 来源文件：{row['filename']}",
    )
    return json_response({"dataset": dataset_summary(row, 0)})


def api_admin_list_datasets(req: Request):
    conn = req.conn
    rows = conn.execute(f"SELECT {DATASET_LIGHT_COLS} FROM datasets ORDER BY id DESC").fetchall()
    perm_counts = {
        r["dataset_id"]: r["c"]
        for r in conn.execute("SELECT dataset_id, COUNT(DISTINCT user_id) AS c FROM permissions GROUP BY dataset_id").fetchall()
    }
    return json_response({"datasets": [dataset_summary(r, perm_counts.get(r["id"], 0)) for r in rows]})


def api_admin_get_dataset(req: Request, ds_id: int):
    conn = req.conn
    row = get_dataset(conn, ds_id)
    if row is None:
        raise ApiError(404, "数据表不存在")
    columns = json.loads(row["columns_json"] or "[]")
    counts = key_value_counts(conn, ds_id)
    key_values = [
        {"value": v, "label": sheet_model.value_label(v), "count": c}
        for v, c in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    ]
    stats = [{"index": ci, "name": cname, "is_key": ci == row["key_col"]} for ci, cname in enumerate(columns)]
    preview_rows = []
    for r in conn.execute("SELECT data_json FROM dataset_rows WHERE dataset_id=? ORDER BY row_index LIMIT 60", (ds_id,)).fetchall():
        preview_rows.append(_row_display(r["data_json"], len(columns)))
    authorized = conn.execute("SELECT COUNT(DISTINCT user_id) AS c FROM permissions WHERE dataset_id=?", (ds_id,)).fetchone()["c"]
    data = dataset_summary(row, authorized)
    data.update(
        {
            "columns": columns,
            "key_values": key_values,
            "column_stats": stats,
            "preview_rows": preview_rows,
            "preview_limit": 60,
            "stale_permissions": _stale_permission_count(conn, ds_id),
        }
    )
    return json_response({"dataset": data})


def api_admin_get_workbook(req: Request, ds_id: int):
    """返回整本工作簿的 Luckysheet 快照（供在线编辑器加载）。"""
    conn = req.conn
    row = get_dataset_with_snapshot(conn, ds_id)
    if row is None:
        raise ApiError(404, "数据表不存在")
    snap = _load_snapshot(row)
    return json_response({"dataset": dataset_summary(row), "snapshot": snap})


def api_admin_save_workbook(req: Request, ds_id: int):
    """在线编辑保存：整本快照覆盖写回，重新推导表头/权限列/行数据。"""
    conn = req.conn
    row = get_dataset_with_snapshot(conn, ds_id)
    if row is None:
        raise ApiError(404, "数据表不存在")
    d = req.json(MAX_SNAPSHOT_BODY)
    snap = _normalize_snapshot(d.get("snapshot"))
    sheets = snap["sheets"]
    sheet = sheet_model.find_sheet(sheets, row["sheet_id"])
    if sheet is None:
        raise ApiError(400, "不能删除作为权限数据源的工作表；如需改用其他工作表，请重新上传该表格")

    stored_key = row["key_column_name"] or ""
    stored_header = row["header_row"]
    try:
        # 先按当前表头自动识别（适配上方插入/删除行），并沿用原权限列名定位
        table = sheet_model.derive_table(
            snap, sheet["index"], header_row=None, key_col=row["key_col"], key_column_name=stored_key or None
        )
    except sheet_model.SnapshotError as e:
        raise ApiError(400, str(e))
    if stored_key and table["key_column_name"] != stored_key and isinstance(stored_header, int) and stored_header >= 0:
        # 自动识别的表头里找不到原权限列名时，退回原表头行再试一次
        try:
            alt = sheet_model.derive_table(
                snap, sheet["index"], header_row=stored_header, key_col=row["key_col"], key_column_name=stored_key
            )
        except sheet_model.SnapshotError:
            alt = None
        if alt is not None and alt["key_column_name"] == stored_key:
            table = alt
    key_resolved = (not stored_key) or table["key_column_name"] == stored_key

    try:
        with conn:
            conn.execute(
                "UPDATE datasets SET snapshot_json=?, sheet_name=?, header_row=?, key_column_name=?, columns_json=?, key_col=?, row_count=? WHERE id=?",
                (
                    json_dump(snap),
                    table["sheet_name"],
                    table["header_row"],
                    table["key_column_name"],
                    json.dumps(table["columns"], ensure_ascii=False),
                    table["key_col"],
                    len(table["rows"]),
                    ds_id,
                ),
            )
            _replace_dataset_rows(conn, ds_id, table)
    except Exception:
        traceback.print_exc()
        raise ApiError(500, "保存表格失败，请重试")

    updated = get_dataset(conn, ds_id)
    authorized = conn.execute("SELECT COUNT(DISTINCT user_id) AS c FROM permissions WHERE dataset_id=?", (ds_id,)).fetchone()["c"]
    key_note = f" · 权限列：{table['key_column_name']}" if table["key_column_name"] else ""
    write_audit(req, "dataset_save", target=f"数据表「{row['name']}」", detail=f"在线编辑保存 · 共 {len(table['rows'])} 行{key_note}")
    return json_response(
        {
            "ok": True,
            "dataset": dataset_summary(updated, authorized),
            "key_resolved_by_name": key_resolved,
            "previous_key_column": stored_key,
            "stale_permissions": _stale_permission_count(conn, ds_id),
        }
    )


def api_admin_patch_dataset(req: Request, ds_id: int):
    conn = req.conn
    row = get_dataset(conn, ds_id)
    if row is None:
        raise ApiError(404, "数据表不存在")
    d = req.json()
    columns = json.loads(row["columns_json"] or "[]")
    updates = []
    params = []
    notes = []
    cleared = 0
    if "name" in d:
        name = str(d.get("name") or "").strip()
        if not (1 <= len(name) <= 80):
            raise ApiError(400, "数据表名称需为 1–80 个字符")
        updates.append("name=?")
        params.append(name)
        if name != row["name"]:
            notes.append(f"名称由「{row['name']}」改为「{name}」")

    target_col = None
    if "key_column_name" in d:
        nm = str(d.get("key_column_name") or "").strip()
        if nm not in columns:
            raise ApiError(400, "权限列不存在")
        target_col = columns.index(nm)
    elif "key_col" in d:
        kc = d.get("key_col")
        if not isinstance(kc, int) or isinstance(kc, bool) or not (0 <= kc < len(columns)):
            raise ApiError(400, "权限列无效")
        target_col = kc

    key_changed = False
    if target_col is not None:
        new_name = columns[target_col]
        if target_col != row["key_col"]:
            key_changed = True
            updates.extend(["key_col=?", "key_column_name=?"])
            params.extend([target_col, new_name])
            notes.append(f"权限列由「{key_column_of(row)}」改为「{new_name}」")
        elif new_name != (row["key_column_name"] or ""):
            updates.append("key_column_name=?")
            params.append(new_name)
    if not updates:
        raise ApiError(400, "没有需要更新的内容")

    with conn:
        conn.execute(f"UPDATE datasets SET {', '.join(updates)} WHERE id=?", [*params, ds_id])
        if key_changed:
            # 权限列变了：清空已有授权，并按新列重算每行的主键值
            cur = conn.execute("DELETE FROM permissions WHERE dataset_id=?", (ds_id,))
            cleared = cur.rowcount or 0
            rows = conn.execute("SELECT row_index, data_json FROM dataset_rows WHERE dataset_id=?", (ds_id,)).fetchall()
            new_keys = []
            for r in rows:
                cells = json.loads(r["data_json"] or "[]")
                text = str(cells[target_col]) if isinstance(cells, list) and target_col < len(cells) else ""
                new_keys.append((sheet_model.canon_from_text(text), ds_id, r["row_index"]))
            conn.executemany("UPDATE dataset_rows SET key_value=? WHERE dataset_id=? AND row_index=?", new_keys)
    updated = get_dataset(conn, ds_id)
    if key_changed:
        notes.append(f"原有 {cleared} 条授权已清空，需按新权限列重新授权")
    write_audit(req, "dataset_update", target=f"数据表「{updated['name']}」", detail="；".join(notes) or "修改数据表设置")
    return json_response({"ok": True, "perms_cleared": cleared, "dataset": dataset_summary(updated)})


def api_admin_delete_dataset(req: Request, ds_id: int):
    conn = req.conn
    row = get_dataset(conn, ds_id)
    if row is None:
        raise ApiError(404, "数据表不存在")
    with conn:
        conn.execute("DELETE FROM datasets WHERE id=?", (ds_id,))
    write_audit(req, "dataset_delete", target=f"数据表「{row['name']}」", detail=f"删除数据表（{row['row_count']} 行）及其全部授权关系")
    return json_response({"ok": True})


def api_admin_download_dataset(req: Request, ds_id: int):
    conn = req.conn
    row = get_dataset_with_snapshot(conn, ds_id)
    if row is None:
        raise ApiError(404, "数据表不存在")
    snap = _load_snapshot(row)
    fmt = (req.q("format") or "xlsx").strip().lower()
    day = datetime.fromtimestamp(now()).strftime("%Y%m%d")
    name_part = safe_filename_part(row["name"])
    sid = (req.q("sheet_id") or "").strip()
    row_count = row["row_count"]
    if fmt == "xlsx":
        try:
            data = sheet_model.export_workbook(snap, sheet_id=(sid or None))
        except sheet_model.SnapshotError as e:
            raise ApiError(400, str(e))
        if sid:
            sheet = sheet_model.find_sheet(snap.get("sheets") or [], sid)
            title = safe_filename_part((sheet or {}).get("name") or "工作表", 40)
            filename = f"{name_part}_{title}_{day}.xlsx"
        else:
            filename = f"{name_part}_全表_{day}.xlsx"
        ctype = XLSX_MIME
    elif fmt == "csv":
        try:
            table = sheet_model.derive_table(
                snap, row["sheet_id"], header_row=row["header_row"], key_col=row["key_col"], key_column_name=row["key_column_name"] or None
            )
        except LookupError:
            raise ApiError(400, "数据表的工作表不存在，请重新上传")
        except sheet_model.SnapshotError as e:
            raise ApiError(400, str(e))
        data = sheet_model.build_csv_rows(table["columns"], [r["display"] for r in table["rows"]])
        row_count = len(table["rows"])
        filename = f"{name_part}_全表_{day}.csv"
        ctype = "text/csv; charset=utf-8"
    else:
        raise ApiError(400, "不支持的导出格式")
    log_download(conn, req.user, row, "全部数据", row_count, fmt)
    write_audit(req, "data_download", target=f"数据表「{row['name']}」", detail=f"管理员导出全表 · {fmt.upper()} · {row_count} 行")
    return file_response(data, filename, ctype)


def api_admin_dataset_values(req: Request, ds_id: int):
    conn = req.conn
    dataset = get_dataset(conn, ds_id)
    if dataset is None:
        raise ApiError(404, "数据表不存在")
    q = (req.q("q") or "").strip().lower()
    counts = key_value_counts(conn, ds_id)
    items = [(v, c) for v, c in counts.items() if not q or q in sheet_model.value_label(v).lower() or q in v.lower()]
    items.sort(key=lambda kv: (-kv[1], kv[0]))
    total = len(items)
    limit = parse_int(req.q("limit", "300") or "300", 300, 1, 2000)
    items = items[:limit]
    return json_response(
        {
            "dataset_id": ds_id,
            "key_column": key_column_of(dataset),
            "total": total,
            "values": [{"value": v, "label": sheet_model.value_label(v), "count": c} for v, c in items],
        }
    )


# ============================================================
# 管理端：用户与授权
# ============================================================
def _list_perms_for_users(conn, users: list) -> dict[int, list]:
    ds_names = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM datasets").fetchall()}
    out: dict[int, list] = {}
    for u in users:
        if u["role"] == "admin":
            out[u["id"]] = []
            continue
        rows = conn.execute("SELECT dataset_id, key_value FROM permissions WHERE user_id=? ORDER BY dataset_id", (u["id"],)).fetchall()
        grouped: dict[int, list] = {}
        for r in rows:
            grouped.setdefault(r["dataset_id"], []).append(r["key_value"])
        perms = []
        for dsid, keys in grouped.items():
            if dsid not in ds_names:
                continue
            all_flag = ALL_VALUE in keys
            vals = sorted(k for k in keys if k != ALL_VALUE)
            perms.append(
                {
                    "dataset_id": dsid,
                    "dataset_name": ds_names[dsid],
                    "all": all_flag,
                    "values": vals,
                }
            )
        out[u["id"]] = perms
    return out


def _normalize_perms(conn, perms) -> list[tuple[int, str]]:
    """校验并展开权限配置为 (dataset_id, key_value) 列表。"""
    if perms is None:
        return []
    if not isinstance(perms, list):
        raise ApiError(400, "授权配置格式不正确")
    result: list[tuple[int, str]] = []
    seen = set()
    for item in perms:
        if not isinstance(item, dict):
            raise ApiError(400, "授权配置格式不正确")
        ds_id = item.get("dataset_id")
        if not isinstance(ds_id, int) or isinstance(ds_id, bool):
            raise ApiError(400, "授权配置中的数据表无效")
        dataset = get_dataset(conn, ds_id)
        if dataset is None:
            raise ApiError(400, "授权配置中包含不存在的数据表")
        if item.get("all"):
            key = (ds_id, ALL_VALUE)
            if key not in seen:
                seen.add(key)
                result.append(key)
            continue
        values = item.get("values") or []
        if not isinstance(values, list):
            raise ApiError(400, "授权值格式不正确")
        if not values:
            continue
        valid = {r["key_value"] for r in conn.execute("SELECT DISTINCT key_value FROM dataset_rows WHERE dataset_id=?", (ds_id,)).fetchall()}
        for v in values:
            if not isinstance(v, str) or v not in valid:
                raise ApiError(400, f"授权值「{str(v)[:40]}」不在该表的权限列中")
            key = (ds_id, v)
            if key not in seen:
                seen.add(key)
                result.append(key)
    return result


def _replace_perms(conn, user_id: int, pairs: list[tuple[int, str]]) -> None:
    conn.execute("DELETE FROM permissions WHERE user_id=?", (user_id,))
    if pairs:
        conn.executemany("INSERT OR IGNORE INTO permissions(user_id, dataset_id, key_value) VALUES (?,?,?)", [(user_id, ds, kv) for ds, kv in pairs])


def _enabled_admin_count(conn, exclude_id: int | None = None) -> int:
    if exclude_id is None:
        return conn.execute("SELECT COUNT(*) AS c FROM users WHERE role='admin' AND disabled=0").fetchone()["c"]
    return conn.execute("SELECT COUNT(*) AS c FROM users WHERE role='admin' AND disabled=0 AND id<>?", (exclude_id,)).fetchone()["c"]


def api_admin_list_users(req: Request):
    conn = req.conn
    users = conn.execute("SELECT * FROM users ORDER BY id").fetchall()
    perms_map = _list_perms_for_users(conn, users)
    out = []
    for u in users:
        item = user_public(u)
        item.update(
            {
                "disabled": bool(u["disabled"]),
                "created_at": u["created_at"],
                "perms": perms_map.get(u["id"], []),
            }
        )
        out.append(item)
    return json_response({"users": out})


def api_admin_create_user(req: Request):
    conn = req.conn
    d = req.json()
    username = str(d.get("username") or "").strip()
    password = d.get("password") or ""
    role = d.get("role") or "user"
    display_name = str(d.get("display_name") or "").strip()[:40] or username
    err = auth_mod.validate_username(username) or auth_mod.validate_password(password)
    if err:
        raise ApiError(400, err)
    if role not in ("user", "admin"):
        raise ApiError(400, "角色无效")
    if conn.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone():
        raise ApiError(409, "用户名已存在")
    pairs = _normalize_perms(conn, d.get("perms")) if role == "user" else []
    with conn:
        cur = conn.execute(
            "INSERT INTO users(username, display_name, password_hash, role, created_at) VALUES (?,?,?,?,?)",
            (username, display_name, auth_mod.hash_password(password), role, now()),
        )
        uid = cur.lastrowid
        _replace_perms(conn, uid, pairs)
    user = conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    detail = f"角色：{'管理员' if role == 'admin' else '普通成员'}"
    if role == "user":
        detail += f" · 授权：{perms_brief(conn, pairs)}"
    write_audit(req, "user_create", target=f"账号「{username}」", detail=detail)
    return json_response({"user": user_public(user)})


def api_admin_update_user(req: Request, user_id: int):
    conn = req.conn
    target = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    if target is None:
        raise ApiError(404, "用户不存在")
    d = req.json()
    fields = []
    params = []
    notes = []
    if "display_name" in d:
        dn = str(d.get("display_name") or "").strip()[:40] or target["username"]
        fields.append("display_name=?")
        params.append(dn)
        if dn != (target["display_name"] or ""):
            notes.append(f"显示名称改为「{dn}」")
    new_role = target["role"]
    if "role" in d:
        if d["role"] not in ("user", "admin"):
            raise ApiError(400, "角色无效")
        new_role = d["role"]
        if target["role"] == "admin" and new_role == "user" and _enabled_admin_count(conn, target["id"]) == 0:
            raise ApiError(400, "至少需要保留一个可用的管理员账号")
        if new_role != target["role"]:
            notes.append(f"角色由{'管理员' if target['role'] == 'admin' else '普通成员'}改为{'管理员' if new_role == 'admin' else '普通成员'}")
        fields.append("role=?")
        params.append(new_role)
    new_disabled = bool(target["disabled"])
    if "disabled" in d:
        new_disabled = bool(d["disabled"])
        if new_disabled and target["id"] == req.user["id"]:
            raise ApiError(400, "不能停用当前登录的账号")
        if new_disabled and target["role"] == "admin" and not target["disabled"] and _enabled_admin_count(conn, target["id"]) == 0:
            raise ApiError(400, "至少需要保留一个可用的管理员账号")
        if new_disabled != bool(target["disabled"]):
            notes.append("停用账号" if new_disabled else "启用账号")
        fields.append("disabled=?")
        params.append(1 if new_disabled else 0)
    if d.get("password"):
        err = auth_mod.validate_password(d["password"])
        if err:
            raise ApiError(400, err)
        fields.append("password_hash=?")
        params.append(auth_mod.hash_password(d["password"]))
        notes.append("重置登录密码")
    perms_pairs = None
    if new_role == "user" and "perms" in d:
        perms_pairs = _normalize_perms(conn, d.get("perms"))
        notes.append(f"修改数据授权：{perms_brief(conn, perms_pairs)}")
    with conn:
        if fields:
            params.append(user_id)
            conn.execute(f"UPDATE users SET {', '.join(fields)} WHERE id=?", params)
        if new_role == "admin":
            conn.execute("DELETE FROM permissions WHERE user_id=?", (user_id,))
        elif perms_pairs is not None:
            _replace_perms(conn, user_id, perms_pairs)
    if new_role == "admin" and target["role"] != "admin":
        notes.append("已切换为管理员，原有数据授权已清空")
    if (d.get("password") or new_disabled or new_role != target["role"]) and target["id"] != req.user["id"]:
        auth_mod.delete_other_sessions(conn, user_id, keep_token=None)
    elif d.get("password"):
        auth_mod.delete_other_sessions(conn, user_id, keep_token=req.cookie(SESSION_COOKIE))
    updated = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    perms_map = _list_perms_for_users(conn, [updated])
    item = user_public(updated)
    item.update({"disabled": bool(updated["disabled"]), "created_at": updated["created_at"], "perms": perms_map.get(user_id, [])})
    write_audit(req, "user_update", target=f"账号「{target['username']}」", detail="；".join(notes) or "修改账号信息")
    return json_response({"user": item})


def api_admin_delete_user(req: Request, user_id: int):
    conn = req.conn
    target = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    if target is None:
        raise ApiError(404, "用户不存在")
    if target["id"] == req.user["id"]:
        raise ApiError(400, "不能删除当前登录的账号")
    if target["role"] == "admin" and _enabled_admin_count(conn, target["id"]) == 0:
        raise ApiError(400, "至少需要保留一个可用的管理员账号")
    with conn:
        conn.execute("DELETE FROM users WHERE id=?", (user_id,))
    write_audit(req, "user_delete", target=f"账号「{target['username']}」", detail=f"删除账号（{'管理员' if target['role'] == 'admin' else '普通成员'}）及其全部授权关系")
    return json_response({"ok": True})


def api_admin_downloads(req: Request):
    limit = parse_int(req.q("limit", "200") or "200", 200, 1, 1000)
    rows = req.conn.execute("SELECT * FROM downloads ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    items = []
    for r in rows:
        items.append(
            {
                "id": r["id"],
                "username": r["username"],
                "dataset_id": r["dataset_id"],
                "dataset_name": r["dataset_name"],
                "scope": r["scope"],
                "row_count": r["row_count"],
                "format": r["format"],
                "created_at": r["created_at"],
            }
        )
    return json_response({"downloads": items})


def api_admin_audit_logs(req: Request):
    """操作日志查询（仅管理员路由可访问）。支持按操作类型筛选、关键词搜索与分页。"""
    conn = req.conn
    page = parse_int(req.q("page"), 1, 1, 100000)
    page_size = parse_int(req.q("page_size"), 50, 1, 200)
    action = (req.q("action") or "").strip()
    q = (req.q("q") or "").strip()[:80]
    where = []
    params: list = []
    if action:
        where.append("action=?")
        params.append(action)
    if q:
        like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        where.append(
            "(username LIKE ? ESCAPE '\\' OR display_name LIKE ? ESCAPE '\\' OR target LIKE ? ESCAPE '\\' "
            "OR detail LIKE ? ESCAPE '\\' OR ip LIKE ? ESCAPE '\\' OR action_label LIKE ? ESCAPE '\\')"
        )
        params.extend([like] * 6)
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    # 同一个读事务里完成统计、明细与操作类型计数，避免并发写入时三者不一致
    conn.execute("BEGIN")
    try:
        total = conn.execute(f"SELECT COUNT(*) AS c FROM audit_logs{clause}", params).fetchone()["c"]
        rows = conn.execute(
            f"SELECT * FROM audit_logs{clause} ORDER BY id DESC LIMIT ? OFFSET ?",
            [*params, page_size, (page - 1) * page_size],
        ).fetchall()
        action_rows = conn.execute("SELECT action, COUNT(*) AS c FROM audit_logs GROUP BY action ORDER BY c DESC, action").fetchall()
    finally:
        conn.commit()
    items = [
        {
            "id": r["id"],
            "user_id": r["user_id"],
            "username": r["username"],
            "display_name": r["display_name"],
            "role": r["role"],
            "action": r["action"],
            "action_label": AUDIT_LABELS.get(r["action"], r["action_label"] or r["action"]),
            "target": r["target"],
            "detail": r["detail"],
            "ip": r["ip"],
            "user_agent": r["user_agent"],
            "created_at": r["created_at"],
        }
        for r in rows
    ]
    actions = [
        {"action": r["action"], "label": AUDIT_LABELS.get(r["action"], r["action"]), "count": r["c"]}
        for r in action_rows
    ]
    return json_response({"logs": items, "total": total, "page": page, "page_size": page_size, "actions": actions})


# ============================================================
# 路由
# ============================================================
ROUTES = [
    ("GET", r"^/api/health\Z", api_health, "public"),
    ("GET", r"^/api/status\Z", api_status, "public"),
    ("POST", r"^/api/setup\Z", api_setup, "public"),
    ("POST", r"^/api/login\Z", api_login, "public"),
    ("POST", r"^/api/logout\Z", api_logout, "public"),
    ("GET", r"^/api/me\Z", api_me, "user"),
    ("POST", r"^/api/me/password\Z", api_change_password, "user"),
    ("GET", r"^/api/portal/summary\Z", api_portal_summary, "user"),
    ("GET", r"^/api/portal/datasets/(?P<ds_id>\d+)/rows\Z", api_portal_rows, "user"),
    ("GET", r"^/api/portal/datasets/(?P<ds_id>\d+)/download\Z", api_portal_download, "user"),
    ("POST", r"^/api/admin/datasets\Z", api_admin_create_dataset, "admin"),
    ("GET", r"^/api/admin/datasets\Z", api_admin_list_datasets, "admin"),
    ("GET", r"^/api/admin/datasets/(?P<ds_id>\d+)\Z", api_admin_get_dataset, "admin"),
    ("PATCH", r"^/api/admin/datasets/(?P<ds_id>\d+)\Z", api_admin_patch_dataset, "admin"),
    ("DELETE", r"^/api/admin/datasets/(?P<ds_id>\d+)\Z", api_admin_delete_dataset, "admin"),
    ("GET", r"^/api/admin/datasets/(?P<ds_id>\d+)/workbook\Z", api_admin_get_workbook, "admin"),
    ("PUT", r"^/api/admin/datasets/(?P<ds_id>\d+)/workbook\Z", api_admin_save_workbook, "admin"),
    ("GET", r"^/api/admin/datasets/(?P<ds_id>\d+)/download\Z", api_admin_download_dataset, "admin"),
    ("GET", r"^/api/admin/datasets/(?P<ds_id>\d+)/values\Z", api_admin_dataset_values, "admin"),
    ("GET", r"^/api/admin/users\Z", api_admin_list_users, "admin"),
    ("POST", r"^/api/admin/users\Z", api_admin_create_user, "admin"),
    ("PATCH", r"^/api/admin/users/(?P<user_id>\d+)\Z", api_admin_update_user, "admin"),
    ("DELETE", r"^/api/admin/users/(?P<user_id>\d+)\Z", api_admin_delete_user, "admin"),
    ("GET", r"^/api/admin/downloads\Z", api_admin_downloads, "admin"),
    ("GET", r"^/api/admin/audit-logs\Z", api_admin_audit_logs, "admin"),
]
_COMPILED_ROUTES = [(m, re.compile(p), h, a) for m, p, h, a in ROUTES]


def _serve_static(path: str) -> Response:
    path = unquote(path or "")
    if path == "/" or path == "/index.html":
        rel = "index.html"
    elif path.startswith("/static/"):
        rel = path[len("/static/") :]
    else:
        raise ApiError(404, "页面不存在")
    parts = rel.split("/")
    if not parts or any(not re.fullmatch(r"[A-Za-z0-9_.\-]+", seg) or seg.startswith(".") or ".." in seg for seg in parts):
        raise ApiError(404, "页面不存在")
    full = os.path.abspath(os.path.join(STATIC_DIR, *parts))
    static_root = os.path.abspath(STATIC_DIR)
    if not (full == static_root or full.startswith(static_root + os.sep)):
        raise ApiError(404, "页面不存在")
    if not os.path.isfile(full):
        raise ApiError(404, "页面不存在")
    ext = os.path.splitext(full)[1].lower()
    ctype = STATIC_TYPES.get(ext, "application/octet-stream")
    with open(full, "rb") as fh:
        data = fh.read()
    cache = "public, max-age=86400" if parts[0] == "vendor" else "no-cache"
    return Response(status=200, body=data, headers={"Cache-Control": cache}, content_type=ctype)


def dispatch(req: Request) -> Response:
    path = req.path
    if path.startswith("/api/"):
        if req.method not in ("GET", "HEAD", "OPTIONS") and req.headers.get("x-requested-with") != "XMLHttpRequest":
            raise ApiError(403, "请求校验失败，请刷新页面后重试")
        for method, pattern, handler, access in _COMPILED_ROUTES:
            if method != req.method:
                continue
            m = pattern.match(path)
            if not m:
                continue
            conn = get_db()
            req.conn = conn
            try:
                if access != "public":
                    user = auth_mod.get_user_by_token(conn, req.cookie(SESSION_COOKIE))
                    if user is None:
                        raise ApiError(401, "登录已失效，请重新登录")
                    if access == "admin" and user["role"] != "admin":
                        raise ApiError(403, "需要管理员权限")
                    req.user = user
                kwargs = {}
                for k, v in m.groupdict().items():
                    kwargs[k] = int(v) if k.endswith("_id") else v
                return handler(req, **kwargs)
            finally:
                conn.close()
        raise ApiError(404, "接口不存在")
    if req.method not in ("GET", "HEAD"):
        raise ApiError(404, "页面不存在")
    return _serve_static(path)


def application(environ, start_response):
    req = Request(environ)
    try:
        resp = dispatch(req)
    except ApiError as exc:
        resp = error_response(exc.status, exc.message)
    except Exception:
        traceback.print_exc()
        resp = error_response(500, "服务器开小差了，请稍后再试")
    headers = [(k, v) for k, v in resp.headers.items() if k.lower() != "content-length"]
    headers.append(("Content-Length", str(len(resp.body))))
    body = b"" if req.method == "HEAD" else resp.body
    start_response(f"{resp.status} {_status_text(resp.status)}", headers)
    return [body]


_STATUS_TEXT = {
    200: "OK",
    201: "Created",
    204: "No Content",
    400: "Bad Request",
    401: "Unauthorized",
    403: "Forbidden",
    404: "Not Found",
    405: "Method Not Allowed",
    409: "Conflict",
    413: "Payload Too Large",
    429: "Too Many Requests",
    500: "Internal Server Error",
}


def _status_text(code: int) -> str:
    return _STATUS_TEXT.get(code, "OK")


def main() -> None:
    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", "8000"))
    init_db()
    httpd = make_server(host, port, application)
    print(f"[sheetgate] serving on http://{host}:{port}  data_dir={data_dir()}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
