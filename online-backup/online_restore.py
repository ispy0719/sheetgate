"""核对 / 重建线上实例（配合 online_backup.py 使用）。

用法（在任意目录执行）：
    python online_restore.py check <base_url> <admin_username> <admin_password> <backup.json>
    python online_restore.py apply <base_url> <admin_username> <admin_password> <backup.json> [--temp-password <pw>]

check：只读，逐项对比备份与线上现状（账号/角色/停用/授权、数据表/行数/权限列/快照），有差异退出码 1。
apply：把线上补齐成备份的样子（可重复执行，幂等）：
       · 线上被清空（needs_setup=true）时先用给定管理员账号初始化；
       · 缺失的数据表按原顺序用快照重建（数据表 ID 会变，授权按 旧ID→新ID 映射）；
       · 缺失的账号用临时密码创建（线上密码哈希无法导出），已存在的账号不改密码；
       · 已存在账号的角色/显示名/停用状态/授权与备份不一致时用接口修正。
       只使用 Python 标准库。
"""
from __future__ import annotations

import hashlib
import json
import secrets
import sys

from online_client import ApiFail, Client

PW_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789"


def snap_hash(snap) -> str:
    raw = json.dumps(snap, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def norm_perms(perms, by_id: bool = False) -> list:
    """归一化授权便于比较。跨实例比较按表名（ID 可能变化），同实例比较按 ID。"""
    out = []
    for p in perms or []:
        if by_id:
            key = f"#{p.get('dataset_id')}"
        else:
            key = p.get("dataset_name") or f"#{p.get('dataset_id')}"
        if p.get("all"):
            out.append((key, None))
        else:
            out.append((key, tuple(sorted(p.get("values") or []))))
    return sorted(out, key=lambda x: (x[0], x[1] is not None, x[1] or ()))


def fmt_perms(perms) -> str:
    parts = []
    for name, vals in norm_perms(perms):
        parts.append(f"「{name}」：{'全部数据' if vals is None else '、'.join(vals)}")
    return "；".join(parts) or "无授权"


def fetch_online(c: Client):
    users = c.api("GET", "/api/admin/users")["users"]
    ds_list = sorted(c.api("GET", "/api/admin/datasets")["datasets"], key=lambda x: x["id"])
    datasets = []
    for d in ds_list:
        detail = c.api("GET", f"/api/admin/datasets/{d['id']}")["dataset"]
        wb = c.api("GET", f"/api/admin/datasets/{d['id']}/workbook")
        datasets.append({"summary": d, "detail": detail, "snapshot": wb["snapshot"]})
    return users, datasets


def kv_pairs(detail) -> list:
    return sorted((str(kv["value"]), int(kv["count"])) for kv in detail.get("key_values") or [])


def compare(backup: dict, users: list, datasets: list) -> tuple[list[str], list[str]]:
    """返回 (问题列表, 提示列表)。问题列表非空表示线上与备份不一致。"""
    issues: list[str] = []
    notes: list[str] = []

    # ---- 数据表 ----
    bds = sorted(backup["datasets"], key=lambda d: d["summary"]["id"])
    bnames = [d["summary"]["name"] for d in bds]
    onames = [d["summary"]["name"] for d in datasets]
    if bnames != onames:
        issues.append(f"数据表列表不一致：备份 {bnames} / 线上 {onames}")
    by_name = {d["summary"]["name"]: d for d in datasets}
    for b in bds:
        s = b["summary"]
        name = s["name"]
        o = by_name.get(name)
        if o is None:
            issues.append(f"数据表「{name}」：线上缺少该表")
            continue
        os_ = o["summary"]
        diffs = []
        for key, label in (
            ("row_count", "行数"),
            ("column_count", "列数"),
            ("key_column", "权限列"),
            ("filename", "来源文件名"),
            ("sheet_name", "工作表名"),
        ):
            if s.get(key) != os_.get(key):
                diffs.append(f"{label} 备份={s.get(key)!r} 线上={os_.get(key)!r}")
        if kv_pairs(b["detail"]) != kv_pairs(o["detail"]):
            diffs.append("权限列取值分布不一致")
        if (b["detail"].get("preview_rows") or []) != (o["detail"].get("preview_rows") or []):
            diffs.append("前 60 行预览内容不一致")
        if diffs:
            issues.append(f"数据表「{name}」：" + "；".join(diffs))
        elif snap_hash(b["snapshot"]) != snap_hash(o["snapshot"]):
            notes.append(f"数据表「{name}」：行数/列/权限列/预览一致，但快照哈希不同（可能仅格式差异）")

    # ---- 账号 ----
    busers = sorted(backup["users"], key=lambda u: u["id"])
    ousers = {u["username"]: u for u in users}
    bnames_set = {u["username"] for u in busers}
    for bu in busers:
        uname = bu["username"]
        ou = ousers.get(uname)
        if ou is None:
            issues.append(f"账号 {uname}：线上缺少该账号")
            continue
        diffs = []
        if ou.get("role") != bu.get("role"):
            diffs.append(f"角色 备份={bu.get('role')} 线上={ou.get('role')}")
        if (ou.get("display_name") or "") != (bu.get("display_name") or ""):
            diffs.append(f"显示名 备份={bu.get('display_name')!r} 线上={ou.get('display_name')!r}")
        if bool(ou.get("disabled")) != bool(bu.get("disabled")):
            diffs.append(f"停用 备份={bool(bu.get('disabled'))} 线上={bool(ou.get('disabled'))}")
        if bu.get("role") == "user" and norm_perms(ou.get("perms")) != norm_perms(bu.get("perms")):
            diffs.append(f"授权 备份=[{fmt_perms(bu.get('perms'))}] 线上=[{fmt_perms(ou.get('perms'))}]")
        if diffs:
            issues.append(f"账号 {uname}：" + "；".join(diffs))
    for u in users:
        if u["username"] not in bnames_set:
            notes.append(f"账号 {u['username']}：线上多出的账号（备份中没有）")

    return issues, notes


def print_report(backup: dict, users: list, datasets: list, issues: list[str], notes: list[str]) -> None:
    print(f"账号：备份 {len(backup['users'])} 个 / 线上 {len(users)} 个；数据表：备份 {len(backup['datasets'])} 张 / 线上 {len(datasets)} 张")
    for d in datasets:
        s = d["summary"]
        print(f"  · 线上数据表#{s['id']} 「{s['name']}」 {s['row_count']} 行 × {s['column_count']} 列 · 权限列「{s['key_column']}」")
    for u in users:
        flag = "（已停用）" if u.get("disabled") else ""
        scope = "管理员（全部数据）" if u.get("role") == "admin" else fmt_perms(u.get("perms"))
        print(f"  · 线上账号 {u['username']}（{u['display_name']}）{flag} -> {scope}")
    if notes:
        print("\n提示：")
        for n in notes:
            print(f"  ! {n}")
    if issues:
        print(f"\n差异（{len(issues)} 项）：")
        for i in issues:
            print(f"  ✗ {i}")
        print("\n结论：线上与备份不一致")
    else:
        print("\n结论：线上与备份一致 ✓")


def build_valid_values(datasets: list) -> dict[int, set]:
    return {d["summary"]["id"]: {str(kv["value"]) for kv in d["detail"].get("key_values") or []} for d in datasets}


def map_perms(bu: dict, id_map: dict[int, int], valid: dict[int, set], warnings: list[str]) -> list[dict]:
    out = []
    uname = bu["username"]
    for p in bu.get("perms") or []:
        old_id = p.get("dataset_id")
        name = p.get("dataset_name")
        new_id = id_map.get(old_id)
        if new_id is None:
            warnings.append(f"账号 {uname}：数据表「{name}」未恢复，跳过该授权")
            continue
        if p.get("all"):
            out.append({"dataset_id": new_id, "all": True})
            continue
        vals = list(p.get("values") or [])
        ok = [v for v in vals if v in valid.get(new_id, set())]
        bad = [v for v in vals if v not in valid.get(new_id, set())]
        if bad:
            warnings.append(f"账号 {uname}：数据表「{name}」的授权值 {'、'.join(bad)} 已不在权限列中，跳过")
        if ok:
            out.append({"dataset_id": new_id, "values": ok})
    return out


def apply_backup(c: Client, backup: dict, login_user: str, login_password: str, temp_password: str | None) -> None:
    st = c.status()
    if st.get("needs_setup"):
        dn = backup["admin"].get("display_name") if backup["admin"]["username"] == login_user else login_user
        c.setup(login_user, login_password, dn or "系统管理员")
        print(f"线上实例已被清空，已用管理员账号「{login_user}」重新初始化")
    else:
        try:
            me = c.login(login_user, login_password)
        except ApiFail as e:
            raise SystemExit(f"登录失败：{e}")
        if me.get("role") != "admin":
            raise SystemExit(f"账号「{login_user}」不是管理员，无法恢复")
    if c.status().get("needs_setup"):
        raise SystemExit("初始化后仍显示 needs_setup=true，中止")

    users, datasets = fetch_online(c)
    warnings: list[str] = []

    # ---- 1. 数据表：按原顺序重建缺失项，建立 旧ID → 新ID 映射 ----
    by_name = {}
    for d in datasets:
        by_name.setdefault(d["summary"]["name"], d)
    id_map: dict[int, int] = {}
    for b in sorted(backup["datasets"], key=lambda d: d["summary"]["id"]):
        s = b["summary"]
        name = s["name"]
        existing = by_name.get(name)
        if existing is not None:
            id_map[s["id"]] = existing["summary"]["id"]
            if existing["summary"].get("row_count") != s.get("row_count"):
                warnings.append(
                    f"数据表「{name}」线上已存在但行数不同（备份 {s.get('row_count')} / 线上 {existing['summary'].get('row_count')}），未覆盖"
                )
            continue
        payload = {
            "name": name,
            "filename": s.get("filename") or name,
            "sheet_id": s.get("sheet_id"),
            "header_row": s.get("header_row"),
            "key_column_name": s.get("key_column"),
            "snapshot": b["snapshot"],
        }
        try:
            created = c.api("POST", "/api/admin/datasets", payload, timeout=300)["dataset"]
        except ApiFail as e:
            raise SystemExit(f"重建数据表「{name}」失败：{e}")
        id_map[s["id"]] = created["id"]
        if created.get("row_count") != s.get("row_count"):
            warnings.append(f"数据表「{name}」重建后行数 {created.get('row_count')} 与备份 {s.get('row_count')} 不一致，请人工检查")
        print(f"已重建数据表「{name}」（新 ID #{created['id']}，{created.get('row_count')} 行）")

    # ---- 2. 账号：缺的创建，有的对齐角色/显示名/停用/授权 ----
    users, datasets = fetch_online(c)
    valid = build_valid_values(datasets)
    ousers = {u["username"]: u for u in users}
    created_users: list[str] = []
    for bu in sorted(backup["users"], key=lambda u: u["id"]):
        uname = bu["username"]
        role = bu.get("role") or "user"
        desired = map_perms(bu, id_map, valid, warnings) if role == "user" else []
        ou = ousers.get(uname)
        if ou is not None:
            body: dict = {}
            if (ou.get("display_name") or "") != (bu.get("display_name") or ""):
                body["display_name"] = bu.get("display_name") or uname
            if bool(ou.get("disabled")) != bool(bu.get("disabled")):
                if ou["id"] == c.me()["id"]:
                    warnings.append(f"账号 {uname}：当前登录账号不能停用自己，已跳过停用状态同步")
                else:
                    body["disabled"] = bool(bu.get("disabled"))
            if ou.get("role") != role:
                body["role"] = role
            if role == "user" and norm_perms(ou.get("perms"), True) != norm_perms(desired, True):
                body["perms"] = desired
            if body:
                try:
                    c.api("PATCH", f"/api/admin/users/{ou['id']}", body)
                except ApiFail as e:
                    raise SystemExit(f"修正账号 {uname} 失败：{e}")
                print(f"已修正账号 {uname}：{', '.join(sorted(body))}")
            continue
        if temp_password is None:
            raise SystemExit(f"需要创建缺失账号 {uname}，但未提供 --temp-password")
        payload = {
            "username": uname,
            "password": temp_password,
            "role": role,
            "display_name": bu.get("display_name") or uname,
        }
        if role == "user":
            payload["perms"] = desired
        try:
            created = c.api("POST", "/api/admin/users", payload)["user"]
        except ApiFail as e:
            raise SystemExit(f"重建账号 {uname} 失败：{e}")
        if bu.get("disabled"):
            try:
                c.api("PATCH", f"/api/admin/users/{created['id']}", {"disabled": True})
            except ApiFail as e:
                warnings.append(f"账号 {uname} 已创建，但设置停用状态失败：{e}")
        created_users.append(uname)
        print(f"已重建账号 {uname}（{'管理员' if role == 'admin' else '普通成员'}，临时密码）")

    if created_users:
        print(f"\n以下 {len(created_users)} 个新建账号的登录密码已重置为临时密码：{'、'.join(created_users)}")
        print("（其余已存在账号的密码保持不变）")
    if warnings:
        print("\n注意：")
        for w in warnings:
            print(f"  ! {w}")


def main() -> None:
    args = sys.argv[1:]
    if len(args) < 5 or args[0] not in ("check", "apply"):
        print(__doc__)
        sys.exit(2)
    mode, base, username, password, backup_path = args[:5]
    temp_password = None
    rest = args[5:]
    if rest:
        if len(rest) == 2 and rest[0] == "--temp-password":
            temp_password = rest[1]
        else:
            raise SystemExit(f"无法识别的参数：{' '.join(rest)}")
    if temp_password is not None and not (6 <= len(temp_password) <= 128):
        raise SystemExit("临时密码长度需为 6–128 位")
    with open(backup_path, "r", encoding="utf-8") as fh:
        backup = json.load(fh)

    c = Client(base)
    c.warmup()
    if mode == "apply":
        if temp_password is None:
            temp_password = "".join(secrets.choice(PW_ALPHABET) for _ in range(12))
            print(f"未指定 --temp-password，已随机生成临时密码：{temp_password}")
        apply_backup(c, backup, username, password, temp_password)
        print()

    # 重新登录并核对（apply 之后会话可能已更新）
    st = c.status()
    if st.get("needs_setup"):
        print("线上实例尚未初始化（needs_setup=true）")
        sys.exit(1)
    try:
        c.login(username, password)
    except ApiFail as e:
        raise SystemExit(f"核对时登录失败：{e}")
    users, datasets = fetch_online(c)
    issues, notes = compare(backup, users, datasets)
    print_report(backup, users, datasets, issues, notes)
    sys.exit(1 if issues else 0)


if __name__ == "__main__":
    main()
