"""从线上实例备份：管理员、用户与授权、每张数据表（含完整 Luckysheet 快照）、下载记录。

用法（在任意目录执行）：
    python online_backup.py <base_url> <admin_username> <admin_password> <out.json>

base_url 要带 sharecode，例如 https://<你的应用域名>/?sharecode=<分享码>
只使用 Python 标准库，不依赖第三方包。备份文件包含数据表全部内容与账号信息（不含密码哈希），请妥善保管。
"""
from __future__ import annotations

import json
import sys
import time

from online_client import ApiFail, Client


def main() -> None:
    if len(sys.argv) != 5:
        print(__doc__)
        sys.exit(2)
    base, username, password, out = sys.argv[1:5]
    c = Client(base)
    c.warmup()
    try:
        me = c.login(username, password)
    except ApiFail as e:
        raise SystemExit(f"登录失败：{e}")
    if me.get("role") != "admin":
        raise SystemExit(f"账号 {username} 不是管理员，无法导出备份")
    if c.status().get("needs_setup"):
        raise SystemExit("线上实例尚未初始化（needs_setup=true），没有可备份的数据")

    users = c.api("GET", "/api/admin/users")["users"]
    ds_list = c.api("GET", "/api/admin/datasets")["datasets"]
    datasets = []
    for d in sorted(ds_list, key=lambda x: x["id"]):
        detail = c.api("GET", f"/api/admin/datasets/{d['id']}")["dataset"]
        wb = c.api("GET", f"/api/admin/datasets/{d['id']}/workbook")
        datasets.append({"summary": d, "detail": detail, "snapshot": wb["snapshot"]})
    try:
        downloads = c.api("GET", "/api/admin/downloads?limit=1000")["downloads"]
    except ApiFail as e:
        print(f"（提示：下载记录未能导出：{e}）")
        downloads = []
    try:
        audit_total = c.api("GET", "/api/admin/audit-logs?page=1&page_size=1").get("total")
    except ApiFail:
        audit_total = None

    backup = {
        "exported_at": time.time(),
        "base": c.origin,
        "admin": {"username": me["username"], "display_name": me["display_name"]},
        "users": users,
        "datasets": datasets,
        "downloads": downloads,
        "audit_total": audit_total,
    }
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(backup, fh, ensure_ascii=False)
    print(f"备份完成：账号 {len(users)} 个，数据表 {len(datasets)} 张，下载记录 {len(downloads)} 条 -> {out}")
    for d in datasets:
        s = d["summary"]
        print(f"  · 数据表#{s['id']} 「{s['name']}」 {s['row_count']} 行 × {s['column_count']} 列 · 权限列「{s['key_column']}」")
    for u in users:
        if u["role"] == "admin":
            desc = "管理员（全部数据）"
        else:
            parts = []
            for p in u.get("perms", []):
                parts.append(f"{p['dataset_name']}：{'全部数据' if p['all'] else '、'.join(p['values'])}")
            desc = "；".join(parts) or "无授权"
        flag = "（已停用）" if u.get("disabled") else ""
        print(f"  · 账号 {u['username']}（{u['display_name']}）{flag} -> {desc}")


if __name__ == "__main__":
    main()
