"""本地自测：备份 → 校验 → 模拟线上被清空 → 恢复 → 再校验。

用法（在 online-backup 目录下）： python selftest_local.py
会在临时目录起两个本地服务（源实例 / 模拟被清空的实例），用完即清理。
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
SHEETGATE = os.path.join(os.path.dirname(HERE), "sheetgate")
sys.path.insert(0, SHEETGATE)
from tests.test_app import styled_snapshot  # noqa: E402

from online_client import ApiFail, Client  # noqa: E402


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class Server:
    def __init__(self, data_dir: str):
        self.data_dir = data_dir
        self.port = free_port()
        env = dict(os.environ, HOST="127.0.0.1", PORT=str(self.port), DATA_DIR=data_dir, PYTHONIOENCODING="utf-8")
        self.proc = subprocess.Popen([sys.executable, "app.py"], cwd=SHEETGATE, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        for _ in range(100):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/api/health", timeout=1) as r:
                    if r.status == 200:
                        return
            except Exception:
                time.sleep(0.1)
        raise RuntimeError("服务未启动")

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}/"

    def stop(self):
        self.proc.terminate()
        try:
            self.proc.wait(timeout=5)
        except Exception:
            self.proc.kill()


def run_tool(script: str, *args) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, script, *args], cwd=HERE, capture_output=True, text=True, encoding="utf-8")


def seed(base: str) -> None:
    c = Client(base)
    c.warmup()
    c.setup("admin", "admin123456", "系统管理员")
    snap = styled_snapshot()
    ds1 = c.api("POST", "/api/admin/datasets", {"name": "资产台账", "filename": "资产台账.xlsx", "sheet_id": "1", "key_column_name": "归属", "snapshot": snap})["dataset"]
    ds2 = c.api("POST", "/api/admin/datasets", {"name": "测试_100%表", "filename": "第二张.xlsx", "sheet_id": "1", "key_column_name": "归属", "snapshot": snap})["dataset"]
    alice = c.api("POST", "/api/admin/users", {"username": "alice", "password": "alice123", "role": "user", "display_name": "张三", "perms": [{"dataset_id": ds1["id"], "values": ["信息"]}, {"dataset_id": ds2["id"], "all": True}]})["user"]
    bob = c.api("POST", "/api/admin/users", {"username": "bob", "password": "bob12345", "role": "user", "display_name": "李四", "perms": [{"dataset_id": ds1["id"], "values": ["后勤"]}]})["user"]
    c.api("PATCH", f"/api/admin/users/{bob['id']}", {"disabled": True})
    c.api("POST", "/api/admin/users", {"username": "carol", "password": "carol123", "role": "admin", "display_name": "管理员二号"})
    # 制造一条失效授权值：把 alice 在 ds1 的授权改成包含「信息」（正常）即可；这里验证数据落库
    assert ds1["row_count"] == 6 and ds2["row_count"] == 6, (ds1, ds2)


def main() -> None:
    tmp = tempfile.mkdtemp(prefix="sg-online-selftest-")
    backup_path = os.path.join(tmp, "backup.json")
    ok = True
    srv_a = srv_b = None
    try:
        # ---------- 源实例：建数据并备份 ----------
        srv_a = Server(os.path.join(tmp, "data_a"))
        seed(srv_a.base)
        r = run_tool("online_backup.py", srv_a.base, "admin", "admin123456", backup_path)
        print("== backup ==\n" + r.stdout + r.stderr)
        assert r.returncode == 0, r.returncode
        with open(backup_path, "r", encoding="utf-8") as fh:
            bk = json.load(fh)
        assert len(bk["users"]) == 4 and len(bk["datasets"]) == 2, (len(bk["users"]), len(bk["datasets"]))
        assert bk["datasets"][0]["summary"]["id"] == 1 and bk["datasets"][1]["summary"]["id"] == 2
        assert "snapshot" in bk["datasets"][0] and bk["datasets"][0]["snapshot"]["sheets"]

        # ---------- 健康实例上 check 应通过 ----------
        r = run_tool("online_restore.py", "check", srv_a.base, "admin", "admin123456", backup_path)
        print("== check on healthy source ==\n" + r.stdout + r.stderr)
        assert r.returncode == 0, r.returncode

        # ---------- apply 在健康实例上应为空操作 ----------
        r = run_tool("online_restore.py", "apply", srv_a.base, "admin", "admin123456", backup_path, "--temp-password", "Temp123456")
        print("== apply on healthy source (expect no changes) ==\n" + r.stdout + r.stderr)
        assert r.returncode == 0 and "已重建" not in r.stdout and "已修正" not in r.stdout, r.stdout

        # ---------- 制造差异：删除 bob，check 应失败 ----------
        c = Client(srv_a.base)
        c.warmup()
        c.login("admin", "admin123456")
        bob_id = next(u["id"] for u in c.api("GET", "/api/admin/users")["users"] if u["username"] == "bob")
        c.api("DELETE", f"/api/admin/users/{bob_id}")
        r = run_tool("online_restore.py", "check", srv_a.base, "admin", "admin123456", backup_path)
        print("== check after deleting bob (expect fail) ==\n" + r.stdout + r.stderr)
        assert r.returncode == 1 and "线上缺少该账号" in r.stdout
        srv_a.stop()
        srv_a = None

        # ---------- 模拟重新发布后被清空 ----------
        srv_b = Server(os.path.join(tmp, "data_b"))
        st = Client(srv_b.base).status()
        assert st["needs_setup"] is True, st
        r = run_tool("online_restore.py", "check", srv_b.base, "admin", "admin123456", backup_path)
        print("== check on wiped instance (expect fail) ==\n" + r.stdout + r.stderr)
        assert r.returncode == 1

        r = run_tool("online_restore.py", "apply", srv_b.base, "admin", "admin123456", backup_path, "--temp-password", "Temp123456")
        print("== apply on wiped instance ==\n" + r.stdout + r.stderr)
        assert r.returncode == 0, r.returncode

        # ---------- 再 apply 一次应幂等 ----------
        r = run_tool("online_restore.py", "apply", srv_b.base, "admin", "admin123456", backup_path, "--temp-password", "Temp123456")
        print("== apply again (idempotent) ==\n" + r.stdout + r.stderr)
        assert r.returncode == 0 and "已重建" not in r.stdout and "已修正" not in r.stdout, r.stdout

        # ---------- 恢复后的业务验证 ----------
        ca = Client(srv_b.base)
        ca.warmup()
        assert ca.login("alice", "Temp123456")["role"] == "user"
        summary = ca.api("GET", "/api/portal/summary")
        got = {d["name"]: (d["all_data"], d["matched_rows"], [v["value"] for v in d["values"]]) for d in summary["datasets"]}
        print("alice portal:", got)
        assert got["资产台账"] == (False, 5, ["信息"]) and got["测试_100%表"] == (True, 6, []), got
        cb = Client(srv_b.base)
        cb.warmup()
        try:
            cb.login("bob", "Temp123456")
            raise AssertionError("bob 应已停用")
        except ApiFail as e:
            assert e.status == 403, e
        cc = Client(srv_b.base)
        cc.warmup()
        assert cc.login("carol", "Temp123456")["role"] == "admin"
        users = cc.api("GET", "/api/admin/users")["users"]
        assert {u["username"] for u in users} == {"admin", "alice", "bob", "carol"}, users
        bob_after = next(u for u in users if u["username"] == "bob")
        assert bob_after["disabled"] is True and bob_after["display_name"] == "李四"
        print("restored users:", [(u["username"], u["role"], u["disabled"]) for u in users])

        # ---------- 删除 alice 后 apply 只补回她 ----------
        alice_id = next(u["id"] for u in users if u["username"] == "alice")
        cc.api("DELETE", f"/api/admin/users/{alice_id}")
        r = run_tool("online_restore.py", "apply", srv_b.base, "admin", "admin123456", backup_path, "--temp-password", "Temp123456")
        print("== apply after deleting alice ==\n" + r.stdout + r.stderr)
        assert r.returncode == 0 and "已重建账号 alice" in r.stdout, r.stdout
        # 数据表 ID 已变化：授权应映射到新 ID
        ca2 = Client(srv_b.base)
        ca2.warmup()
        ca2.login("alice", "Temp123456")
        summary2 = ca2.api("GET", "/api/portal/summary")
        got2 = {d["name"]: (d["all_data"], d["matched_rows"], [v["value"] for v in d["values"]]) for d in summary2["datasets"]}
        assert got2 == got, (got2, got)

        print("\nSELFTEST PASS")
    except Exception:
        ok = False
        raise
    finally:
        for s in (srv_a, srv_b):
            if s is not None:
                s.stop()
        shutil.rmtree(tmp, ignore_errors=True)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
