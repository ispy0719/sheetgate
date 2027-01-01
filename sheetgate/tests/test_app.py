"""端到端测试：真实启动 HTTP 服务，覆盖 Luckysheet 快照模型下的
上传创建 → 在线编辑保存 → 权限重算 → 授权 → 登录 → 预览 → 下载（带样式 xlsx / CSV）全链路。

运行： python -m unittest tests.test_app -v   （在 sheetgate 目录下）
"""
from __future__ import annotations

import csv
import http.client
import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import unittest
from datetime import date
from urllib.parse import quote

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

import openpyxl  # noqa: E402
from openpyxl.utils.datetime import from_excel  # noqa: E402

import app as app_mod  # noqa: E402
import db  # noqa: E402


# ============================================================
# 快照构造工具（与 Luckysheet getAllSheets() 裁剪后的结构一致）
# ============================================================
def cell(v, m=None, **extra):
    c = {"ct": {"fa": "General", "t": "g"}, "v": v}
    if m is None:
        if isinstance(v, bool):
            c["m"] = "TRUE" if v else "FALSE"
        elif isinstance(v, (int, float)):
            c["ct"] = {"fa": "General", "t": "n"}
            c["m"] = str(int(v)) if isinstance(v, float) and v.is_integer() else str(v)
        else:
            c["m"] = str(v)
    else:
        c["m"] = m
    c.update(extra)
    return c


def date_cell(serial: int, text: str):
    return {"ct": {"fa": "yyyy-MM-dd", "t": "d"}, "v": serial, "m": text}


def rows_to_celldata(rows) -> list:
    out = []
    for r, row in enumerate(rows):
        for c, v in enumerate(row):
            if v is None:
                continue
            out.append({"r": r, "c": c, "v": v if isinstance(v, dict) else cell(v)})
    return out


def make_sheet(name, index, rows, order=0, status=None, **extra) -> dict:
    s = {"name": name, "index": str(index), "order": order, "celldata": rows_to_celldata(rows)}
    if status is not None:
        s["status"] = status
    s.update(extra)
    return s


def styled_snapshot() -> dict:
    """带标题合并、表头样式、边框、行高列宽、冻结、公式、日期的两工作表快照。

    权限工作表「资产台账」：第 0 行合并标题，第 1 行表头，第 2~7 行为 6 条数据。
    使用部门：信息科 3 行（2,3,6）、检验科 2 行（4,7）、后勤科 1 行（5）。
    """
    header_style = {"bg": "#DCE6F1", "bl": 1, "ht": 0, "vt": 0, "ff": "微软雅黑", "fs": 11}
    rows = [
        [cell("固定资产台账（2026年度）", bg="#1F3A5F", fc="#FFFFFF", bl=1, fs=16, ht=0)],
        [
            cell("归属", **header_style),
            cell("资产编号", **header_style),
            cell("资产名称", **header_style),
            cell("原值", **header_style),
            cell("入账日期", **header_style),
            cell("使用部门", **header_style),
            cell("备注", **header_style),
            cell("合计", **header_style),
        ],
        [cell("信息"), cell("A001"), cell("服务器"), cell(95000), date_cell(45980, "2025-11-19"), cell("信息科"), cell("=cmd|' /C calc'!A0", bg="#FFF2CC", fc="#C00000"), {"f": "=D3*2", "ct": {"fa": "General", "t": "n"}, "v": 190000, "m": "190000"}],
        [cell("信息"), cell("A002"), cell("防火墙"), cell(50000), date_cell(45981, "2025-11-20"), cell("信息科"), cell(""), {"f": "=D4*2", "ct": {"fa": "General", "t": "n"}, "v": 100000, "m": "100000"}],
        [cell("信息"), cell("A003"), cell("超声仪"), cell(120000), date_cell(45300, "2024-01-05"), cell("检验科"), cell(""), {"f": "=D5*2", "ct": {"fa": "General", "t": "n"}, "v": 240000, "m": "240000"}],
        [cell("后勤"), cell("A004"), cell("打印机"), cell(2300), date_cell(45310, "2024-01-15"), cell("后勤科"), cell(""), {"f": "=D6*2", "ct": {"fa": "General", "t": "n"}, "v": 4600, "m": "4600"}],
        [cell("信息"), cell("A005"), cell("交换机"), cell(7800), date_cell(45320, "2024-01-25"), cell("信息科"), cell(""), {"f": "=D7*2", "ct": {"fa": "General", "t": "n"}, "v": 15600, "m": "15600"}],
        [cell("信息"), cell("A006"), cell("电脑"), cell(5600), date_cell(45330, "2024-02-04"), cell("检验科"), cell(""), {"f": "=D8*2", "ct": {"fa": "General", "t": "n"}, "v": 11200, "m": "11200"}],
    ]
    config = {
        "merge": {"0_0": {"r": 0, "c": 0, "rs": 1, "cs": 8}},
        "rowlen": {"0": 34, "1": 26},
        "columnlen": {"0": 120, "1": 110},
        "borderInfo": [
            {"rangeType": "range", "borderType": "border-all", "style": 1, "color": "#000000", "range": [{"row": [1, 1], "column": [0, 7]}]}
        ],
    }
    sheet1 = make_sheet("资产台账", "1", rows, order=0, status="1", config=config, frozen={"type": "row", "range": {"row_focus": 1, "column_focus": 0}})
    sheet2 = make_sheet(
        "说明",
        "2",
        [["说明"], ["本表用于演示多工作表导出"], ["项目", "内容"], ["版本", "v2"]],
        order=1,
        status="0",
    )
    return {"version": 1, "sheets": [sheet1, sheet2]}


# ============================================================
# HTTP 客户端
# ============================================================
class Client:
    def __init__(self, port: int):
        self.port = port
        self.cookies: dict[str, str] = {}

    def request(self, method: str, path: str, json_body=None, raw: bytes | None = None, headers: dict | None = None, send_csrf: bool = True):
        h = dict(headers or {})
        if method != "GET" and send_csrf:
            h.setdefault("X-Requested-With", "XMLHttpRequest")
        body = raw
        if json_body is not None:
            body = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
            h["Content-Type"] = "application/json"
        if self.cookies:
            h["Cookie"] = "; ".join(f"{k}={v}" for k, v in self.cookies.items())
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        try:
            conn.request(method, path, body=body, headers=h)
            resp = conn.getresponse()
            data = resp.read()
            for k, v in resp.getheaders():
                if k.lower() == "set-cookie":
                    name, _, rest = v.partition("=")
                    self.cookies[name] = rest.split(";", 1)[0]
            return resp.status, resp.getheader("content-type"), data, resp.getheader("content-disposition")
        finally:
            conn.close()

    def get_json(self, path: str):
        st, ct, data, _ = self.request("GET", path)
        return st, json.loads(data.decode("utf-8")) if data else None

    def post_json(self, path: str, obj: dict, **kw):
        st, ct, data, _ = self.request("POST", path, json_body=obj, **kw)
        return st, json.loads(data.decode("utf-8")) if data else None

    def put_json(self, path: str, obj: dict, **kw):
        st, ct, data, _ = self.request("PUT", path, json_body=obj, **kw)
        return st, json.loads(data.decode("utf-8")) if data else None

    def patch_json(self, path: str, obj: dict):
        st, ct, data, _ = self.request("PATCH", path, json_body=obj)
        return st, json.loads(data.decode("utf-8")) if data else None

    def delete(self, path: str):
        st, ct, data, _ = self.request("DELETE", path)
        return st, json.loads(data.decode("utf-8")) if data else None

    def download(self, path: str):
        st, ct, data, cd = self.request("GET", path)
        return st, ct, data, cd


_DROP = object()


class BaseCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="sheetgate-test-")
        os.environ["DATA_DIR"] = cls.tmp
        db.reset_initialized_flag()
        db.init_db()
        cls.httpd = app_mod.make_server("127.0.0.1", 0, app_mod.application)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def new_client(self) -> Client:
        return Client(self.port)

    def setup_admin(self, username="admin", password="admin123", display_name="系统管理员") -> Client:
        c = self.new_client()
        st, data = c.post_json("/api/setup", {"username": username, "password": password, "display_name": display_name})
        self.assertEqual(st, 200, data)
        return c

    def login(self, username: str, password: str) -> Client:
        c = self.new_client()
        st, data = c.post_json("/api/login", {"username": username, "password": password})
        self.assertEqual(st, 200, data)
        return c

    def create_dataset(self, admin: Client, name="资产台账", snapshot=None, key="使用部门", sheet_id="1", filename="资产台账.xlsx", **extra):
        payload = {"name": name, "filename": filename, "key_column_name": key, "snapshot": snapshot or styled_snapshot()}
        if sheet_id is not None:
            payload["sheet_id"] = sheet_id
        payload.update(extra)
        st, data = admin.post_json("/api/admin/datasets", payload)
        self.assertEqual(st, 200, data)
        return data["dataset"]

    def create_user(self, admin: Client, username: str, password="pass1234", perms=None, display_name=None, role="user"):
        st, data = admin.post_json(
            "/api/admin/users",
            {"username": username, "password": password, "role": role, "display_name": display_name or username, "perms": perms or []},
        )
        self.assertEqual(st, 200, data)
        return data["user"]


# ============================================================
# 认证与基础安全
# ============================================================
class AuthTest(BaseCase):
    def test_01_status_setup_guard(self):
        c = self.new_client()
        st, data = c.get_json("/api/status")
        self.assertEqual(st, 200)
        self.assertTrue(data["needs_setup"])
        self.assertIsNone(data["user"])
        st, data = c.get_json("/api/admin/datasets")
        self.assertEqual(st, 401)
        st, data = c.get_json("/api/portal/summary")
        self.assertEqual(st, 401)

        admin = self.setup_admin()
        st, data = c.post_json("/api/setup", {"username": "admin2", "password": "admin12345"})
        self.assertEqual(st, 403)
        st, data = admin.get_json("/api/status")
        self.assertFalse(data["needs_setup"])
        self.assertEqual(data["user"]["role"], "admin")
        st, data = admin.get_json("/api/me")
        self.assertEqual(data["user"]["username"], "admin")

    def test_02_csrf_required_for_writes(self):
        c = self.new_client()
        st, _, data, _ = c.request("POST", "/api/login", json_body={"username": "admin", "password": "admin123"}, send_csrf=False)
        self.assertEqual(st, 403)
        st, _, data, _ = c.request("POST", "/api/setup", json_body={"username": "x", "password": "123456"}, send_csrf=False)
        self.assertEqual(st, 403)

    def test_03_login_failures_and_logout(self):
        admin = self.login("admin", "admin123")
        st, data = admin.post_json("/api/logout", {})
        self.assertEqual(st, 200)
        st, data = admin.get_json("/api/me")
        self.assertEqual(st, 401)

        c = self.new_client()
        for _ in range(5):
            st, data = c.post_json("/api/login", {"username": "ghost", "password": "wrong-pass"})
            self.assertEqual(st, 401)
        st, data = c.post_json("/api/login", {"username": "ghost", "password": "whatever1"})
        self.assertEqual(st, 429)
        # 其他用户名不受影响
        st, data = c.post_json("/api/login", {"username": "other", "password": "wrong"})
        self.assertEqual(st, 401)
        # admin 仍可正常登录
        self.login("admin", "admin123")

    def test_04_removed_legacy_upload_endpoint(self):
        admin = self.login("admin", "admin123")
        st, data = admin.post_json("/api/admin/upload", {})
        self.assertEqual(st, 404)

    def test_05_vendor_static_and_path_traversal(self):
        c = self.new_client()
        st, ct, data, _ = c.request("GET", "/static/vendor/luckysheet/css/luckysheet.css")
        self.assertEqual(st, 200)
        self.assertIn("text/css", ct)
        self.assertGreater(len(data), 10000)
        st, ct, data, _ = c.request("GET", "/static/vendor/luckysheet/plugins/js/plugin.js")
        self.assertEqual(st, 200)
        self.assertIn("javascript", ct)
        st, ct, data, _ = c.request("GET", "/static/vendor/luckyexcel/luckyexcel.umd.js")
        self.assertEqual(st, 200)
        for bad in ("/static/..%2fapp.py", "/static/vendor/%2e%2e/%2e%2e/app.py", "/static/vendor/nope.js"):
            st, _, _, _ = c.request("GET", bad)
            self.assertEqual(st, 404, bad)

    def test_06_legacy_db_migration_adds_columns(self):
        old_dir = os.environ["DATA_DIR"]
        tmp2 = tempfile.mkdtemp(prefix="sheetgate-legacy-")
        try:
            conn = sqlite3.connect(os.path.join(tmp2, "app.db"))
            conn.execute(
                "CREATE TABLE datasets (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, filename TEXT NOT NULL DEFAULT '', "
                "sheet_name TEXT NOT NULL DEFAULT '', columns_json TEXT NOT NULL, col_formats_json TEXT NOT NULL DEFAULT '[]', "
                "key_col INTEGER NOT NULL DEFAULT 0, row_count INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL)"
            )
            conn.commit()
            conn.close()
            os.environ["DATA_DIR"] = tmp2
            db.reset_initialized_flag()
            db.init_db()
            conn = sqlite3.connect(os.path.join(tmp2, "app.db"))
            cols = {r[1] for r in conn.execute("PRAGMA table_info(datasets)").fetchall()}
            conn.close()
            for name in ("sheet_id", "header_row", "key_column_name", "snapshot_json"):
                self.assertIn(name, cols)
        finally:
            os.environ["DATA_DIR"] = old_dir
            db.reset_initialized_flag()
            db.init_db()
            shutil.rmtree(tmp2, ignore_errors=True)


# ============================================================
# 数据表创建 / 查看 / 列表
# ============================================================
class DatasetTest(BaseCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.admin = Client(cls.port)
        st, data = cls.admin.post_json("/api/setup", {"username": "admin", "password": "admin123", "display_name": "系统管理员"})
        assert st == 200, data

    def test_01_create_and_detail(self):
        ds = self.create_dataset(self.admin, name="资产台账A")
        self.assertEqual(ds["name"], "资产台账A")
        self.assertEqual(ds["row_count"], 6)
        self.assertEqual(ds["column_count"], 8)
        self.assertEqual(ds["key_column"], "使用部门")
        self.assertEqual(ds["key_col"], 5)
        self.assertEqual(ds["sheet_name"], "资产台账")
        self.assertEqual(ds["sheet_id"], "1")
        self.assertEqual(ds["header_row"], 1)
        self.assertEqual(ds["authorized_users"], 0)

        st, data = self.admin.get_json(f"/api/admin/datasets/{ds['id']}")
        self.assertEqual(st, 200)
        d = data["dataset"]
        self.assertEqual(d["columns"], ["归属", "资产编号", "资产名称", "原值", "入账日期", "使用部门", "备注", "合计"])
        kv = {v["value"]: v["count"] for v in d["key_values"]}
        self.assertEqual(kv, {"信息科": 3, "检验科": 2, "后勤科": 1})
        self.assertEqual(d["preview_rows"][0][:6], ["信息", "A001", "服务器", "95000", "2025-11-19", "信息科"])
        self.assertEqual(len(d["preview_rows"]), 6)
        self.assertEqual(d["stale_permissions"], 0)
        self.assertEqual([s["is_key"] for s in d["column_stats"]].count(True), 1)

        st, data = self.admin.get_json("/api/admin/datasets")
        self.assertEqual(st, 200)
        found = [x for x in data["datasets"] if x["id"] == ds["id"]]
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["key_column"], "使用部门")

    def test_02_workbook_roundtrip(self):
        ds = self.create_dataset(self.admin, name="资产台账B")
        st, data = self.admin.get_json(f"/api/admin/datasets/{ds['id']}/workbook")
        self.assertEqual(st, 200)
        snap = data["snapshot"]
        self.assertEqual(snap["version"], 1)
        self.assertEqual([s["name"] for s in snap["sheets"]], ["资产台账", "说明"])
        s1 = snap["sheets"][0]
        self.assertEqual(len(s1["celldata"]), 1 + 8 + 6 * 8)  # 标题 1 + 表头 8 + 6 行 × 8 列
        self.assertEqual(s1["config"]["merge"]["0_0"]["cs"], 8)
        self.assertEqual(s1["frozen"]["range"]["row_focus"], 1)
        first = next(i for i in s1["celldata"] if i["r"] == 2 and i["c"] == 7)
        self.assertEqual(first["v"]["f"], "=D3*2")
        for heavy in ("data", "visibledatarow", "visibledatacolumn", "ch_width", "rh_height"):
            self.assertNotIn(heavy, s1)

    def test_03_create_validation(self):
        admin = self.admin
        base = {"name": "校验表", "filename": "x.xlsx", "sheet_id": "1", "key_column_name": "使用部门", "snapshot": styled_snapshot()}

        def send(**over):
            body = dict(base)
            body.update(over)
            for k in [k for k, v in over.items() if v is _DROP]:
                body.pop(k)
            return admin.post_json("/api/admin/datasets", body)

        st, data = send(name="")
        self.assertEqual(st, 400)
        st, data = send(snapshot={"version": 1, "sheets": []})
        self.assertEqual(st, 400)
        st, data = send(snapshot={"sheets": "x"})
        self.assertEqual(st, 400)
        st, data = send(snapshot={"sheets": [{"name": f"S{i}", "index": str(i), "celldata": []} for i in range(31)]})
        self.assertEqual(st, 400)
        self.assertIn("工作表数量", data["error"])
        st, data = send(key_column_name="不存在的列")
        self.assertEqual(st, 400)
        self.assertIn("不存在", data["error"])
        st, data = send(key_column_name="")
        self.assertEqual(st, 400)
        st, data = send(sheet_id="999")
        self.assertEqual(st, 400)
        # 越界的单元格会被清洗而不是报错
        snap = styled_snapshot()
        snap["sheets"][0]["celldata"].append({"r": -1, "c": 0, "v": cell("坏数据")})
        snap["sheets"][0]["celldata"].append({"r": 2, "c": 400, "v": cell("坏数据")})
        snap["sheets"][0]["celldata"].append({"r": "x", "c": 0, "v": cell("坏数据")})
        snap["sheets"][0]["celldata"].append("not-a-dict")
        st, data = send(name="清洗测试", snapshot=snap)
        self.assertEqual(st, 200, data)
        self.assertEqual(data["dataset"]["column_count"], 8)
        # 没有 sheet_id 时取活动工作表（status=1 的 资产台账）
        st, data = send(name="默认表", sheet_id=_DROP)
        self.assertEqual(st, 200, data)
        self.assertEqual(data["dataset"]["sheet_name"], "资产台账")

        # 普通用户访问管理接口 → 403
        self.create_user(admin, "plainuser1")
        uclient = self.login("plainuser1", "pass1234")
        st, data = uclient.post_json("/api/admin/datasets", base)
        self.assertEqual(st, 403)
        st, data = uclient.get_json("/api/admin/datasets")
        self.assertEqual(st, 403)
        ds = self.create_dataset(admin, name="权限测试")
        st, data = uclient.get_json(f"/api/admin/datasets/{ds['id']}/workbook")
        self.assertEqual(st, 403)
        st, data = uclient.put_json(f"/api/admin/datasets/{ds['id']}/workbook", {"snapshot": styled_snapshot()})
        self.assertEqual(st, 403)

        st, data = admin.get_json("/api/admin/datasets/99999")
        self.assertEqual(st, 404)

    def test_04_rename_delete_and_list_isolation(self):
        ds = self.create_dataset(self.admin, name="待重命名")
        st, data = self.admin.patch_json(f"/api/admin/datasets/{ds['id']}", {"name": "新名称"})
        self.assertEqual(st, 200)
        self.assertEqual(data["dataset"]["name"], "新名称")
        st, data = self.admin.patch_json(f"/api/admin/datasets/{ds['id']}", {"name": ""})
        self.assertEqual(st, 400)
        st, data = self.admin.patch_json(f"/api/admin/datasets/{ds['id']}", {})
        self.assertEqual(st, 400)
        st, data = self.admin.delete(f"/api/admin/datasets/{ds['id']}")
        self.assertEqual(st, 200)
        st, data = self.admin.get_json(f"/api/admin/datasets/{ds['id']}")
        self.assertEqual(st, 404)
        st, data = self.admin.delete(f"/api/admin/datasets/{ds['id']}")
        self.assertEqual(st, 404)


# ============================================================
# 在线编辑保存
# ============================================================
class SaveWorkbookTest(BaseCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.admin = Client(cls.port)
        st, data = cls.admin.post_json("/api/setup", {"username": "admin", "password": "admin123", "display_name": "系统管理员"})
        assert st == 200, data

    def _snapshot(self, ds_id):
        st, data = self.admin.get_json(f"/api/admin/datasets/{ds_id}/workbook")
        self.assertEqual(st, 200)
        return data["snapshot"]

    def _save(self, ds_id, snap, expect=200):
        st, data = self.admin.put_json(f"/api/admin/datasets/{ds_id}/workbook", {"snapshot": snap})
        self.assertEqual(st, expect, data)
        return data

    def test_01_insert_column_keeps_key_column_by_name(self):
        ds = self.create_dataset(self.admin, name="插列测试")
        snap = self._snapshot(ds["id"])
        sheet = snap["sheets"][0]
        for item in sheet["celldata"]:
            item["c"] += 1
        sheet["celldata"].append({"r": 1, "c": 0, "v": cell("序号")})
        for i, r in enumerate(range(2, 8)):
            sheet["celldata"].append({"r": r, "c": 0, "v": cell(i + 1)})
        res = self._save(ds["id"], snap)
        self.assertTrue(res["key_resolved_by_name"])
        d = res["dataset"]
        self.assertEqual(d["column_count"], 9)
        self.assertEqual(d["key_col"], 6)
        self.assertEqual(d["key_column"], "使用部门")
        self.assertEqual(d["row_count"], 6)
        st, detail = self.admin.get_json(f"/api/admin/datasets/{ds['id']}")
        dd = detail["dataset"]
        self.assertEqual(dd["columns"][0], "序号")
        self.assertEqual(dd["columns"][6], "使用部门")
        self.assertEqual({v["value"]: v["count"] for v in dd["key_values"]}, {"信息科": 3, "检验科": 2, "后勤科": 1})
        self.assertEqual(dd["preview_rows"][0][0], "1")
        self.assertEqual(dd["preview_rows"][0][6], "信息科")

    def test_02_edit_cells_and_append_row(self):
        ds = self.create_dataset(self.admin, name="改值测试")
        snap = self._snapshot(ds["id"])
        sheet = snap["sheets"][0]
        for item in sheet["celldata"]:
            if item["r"] == 2 and item["c"] == 5:
                item["v"] = cell("信息中心")
        new_row = ["信息", "A007", "投影仪", 3000, "2025-12-01", "信息中心", "", ""]
        for c, val in enumerate(new_row):
            v = date_cell(45992, val) if c == 4 else cell(val)
            sheet["celldata"].append({"r": 8, "c": c, "v": v})
        for item in sheet["celldata"]:
            if item["r"] == 0 and item["c"] == 0:
                item["v"]["v"] = "固定资产台账（2027年度）"
                item["v"]["m"] = "固定资产台账（2027年度）"
        res = self._save(ds["id"], snap)
        self.assertTrue(res["key_resolved_by_name"])
        self.assertEqual(res["dataset"]["row_count"], 7)
        self.assertEqual(res["stale_permissions"], 0)
        st, detail = self.admin.get_json(f"/api/admin/datasets/{ds['id']}")
        dd = detail["dataset"]
        self.assertEqual({v["value"]: v["count"] for v in dd["key_values"]}, {"信息中心": 2, "信息科": 2, "检验科": 2, "后勤科": 1})
        self.assertEqual(dd["preview_rows"][-1][1], "A007")
        st, rows = self.admin.get_json(f"/api/admin/datasets/{ds['id']}/values?q={quote('信息')}")
        self.assertEqual({v["value"] for v in rows["values"]}, {"信息中心", "信息科"})

    def test_03_rename_key_column_falls_back_and_reports_stale_perms(self):
        ds = self.create_dataset(self.admin, name="改列名测试")
        self.create_user(self.admin, "rename_perm_user", perms=[{"dataset_id": ds["id"], "values": ["信息科"]}])
        snap = self._snapshot(ds["id"])
        sheet = snap["sheets"][0]
        for item in sheet["celldata"]:
            if item["r"] == 1 and item["c"] == 5:
                item["v"]["v"] = "归属部门"
                item["v"]["m"] = "归属部门"
            if item["r"] == 2 and item["c"] == 5:
                item["v"] = cell("信息中心")
        res = self._save(ds["id"], snap)
        self.assertFalse(res["key_resolved_by_name"])
        self.assertEqual(res["previous_key_column"], "使用部门")
        self.assertEqual(res["dataset"]["key_column"], "归属部门")
        self.assertEqual(res["dataset"]["key_col"], 5)
        st, detail = self.admin.get_json(f"/api/admin/datasets/{ds['id']}")
        self.assertEqual({v["value"]: v["count"] for v in detail["dataset"]["key_values"]}, {"信息科": 2, "信息中心": 1, "检验科": 2, "后勤科": 1})

        # 把剩余「信息科」全部改掉 → 已授权值失效，stale_permissions 报出来，且用户看不到任何行
        for item in sheet["celldata"]:
            if item["r"] in (3, 6) and item["c"] == 5:
                item["v"] = cell("信息中心")
        res = self._save(ds["id"], snap)
        self.assertEqual(res["stale_permissions"], 1)
        user = self.login("rename_perm_user", "pass1234")
        st, summary = user.get_json("/api/portal/summary")
        self.assertEqual(st, 200)
        self.assertEqual(len(summary["datasets"]), 1)
        self.assertEqual(summary["datasets"][0]["matched_rows"], 0)
        st, rows = user.get_json(f"/api/portal/datasets/{ds['id']}/rows")
        self.assertEqual(st, 200)
        self.assertEqual(rows["rows"], [])
        st, ct, content, _ = user.download(f"/api/portal/datasets/{ds['id']}/download?format=xlsx")
        self.assertEqual(st, 200)
        wb = openpyxl.load_workbook(io.BytesIO(content))
        self.assertEqual(wb.active.max_row, 2)  # 只剩标题行 + 表头行
        st, ct, content, _ = user.download(f"/api/portal/datasets/{ds['id']}/download?format=csv")
        self.assertEqual(st, 200)
        lines = list(csv.reader(io.StringIO(content.decode("utf-8-sig"))))
        self.assertEqual(len(lines), 1)  # 仅表头

    def test_04_cannot_delete_permission_sheet(self):
        ds = self.create_dataset(self.admin, name="删表测试")
        snap = self._snapshot(ds["id"])
        snap["sheets"] = [s for s in snap["sheets"] if s["index"] == "2"]
        st, data = self.admin.put_json(f"/api/admin/datasets/{ds['id']}/workbook", {"snapshot": snap})
        self.assertEqual(st, 400)
        self.assertIn("不能删除", data["error"])
        st, detail = self.admin.get_json(f"/api/admin/datasets/{ds['id']}")
        self.assertEqual(detail["dataset"]["row_count"], 6)

    def test_05_empty_sheet_rejected(self):
        ds = self.create_dataset(self.admin, name="清空测试")
        snap = self._snapshot(ds["id"])
        snap["sheets"][0]["celldata"] = []
        st, data = self.admin.put_json(f"/api/admin/datasets/{ds['id']}/workbook", {"snapshot": snap})
        self.assertEqual(st, 400)
        self.assertIn("没有任何数据", data["error"])

        st, data = self.admin.put_json(f"/api/admin/datasets/{ds['id']}/workbook", {"snapshot": {"sheets": []}})
        self.assertEqual(st, 400)
        st, data = self.admin.put_json(f"/api/admin/datasets/{ds['id']}/workbook", {})
        self.assertEqual(st, 400)
        st, data = self.admin.put_json("/api/admin/datasets/99999/workbook", {"snapshot": styled_snapshot()})
        self.assertEqual(st, 404)

    def test_06_put_requires_csrf(self):
        ds = self.create_dataset(self.admin, name="CSRF测试")
        snap = self._snapshot(ds["id"])
        st, _, data, _ = self.admin.request("PUT", f"/api/admin/datasets/{ds['id']}/workbook", json_body={"snapshot": snap}, send_csrf=False)
        self.assertEqual(st, 403)

    def test_07_save_keeps_sheet_extras_and_second_sheet_editable(self):
        ds = self.create_dataset(self.admin, name="多表编辑")
        snap = self._snapshot(ds["id"])
        sheet2 = snap["sheets"][1]
        self.assertEqual(sheet2["name"], "说明")
        sheet2["celldata"].append({"r": 3, "c": 2, "v": cell("新增")})
        snap["sheets"].append({"name": "汇总", "index": "9", "order": 2, "status": "0", "celldata": [{"r": 0, "c": 0, "v": cell("汇总页")}]})
        res = self._save(ds["id"], snap)
        self.assertTrue(res["key_resolved_by_name"])
        st, data = self.admin.get_json(f"/api/admin/datasets/{ds['id']}/workbook")
        names = [s["name"] for s in data["snapshot"]["sheets"]]
        self.assertEqual(names, ["资产台账", "说明", "汇总"])
        self.assertEqual(len(data["snapshot"]["sheets"][1]["celldata"]), 7)
        # 管理员整表导出包含所有工作表
        st, ct, content, cd = self.admin.download(f"/api/admin/datasets/{ds['id']}/download?format=xlsx")
        self.assertEqual(st, 200)
        wb = openpyxl.load_workbook(io.BytesIO(content))
        self.assertEqual(wb.sheetnames, ["资产台账", "说明", "汇总"])

    def test_08_change_key_column_clears_perms_and_recomputes(self):
        ds = self.create_dataset(self.admin, name="换列测试")
        self.create_user(self.admin, "keychange_user", perms=[{"dataset_id": ds["id"], "values": ["信息科"]}])
        st, data = self.admin.patch_json(f"/api/admin/datasets/{ds['id']}", {"key_column_name": "归属"})
        self.assertEqual(st, 200, data)
        self.assertEqual(data["perms_cleared"], 1)
        self.assertEqual(data["dataset"]["key_column"], "归属")
        self.assertEqual(data["dataset"]["key_col"], 0)
        st, detail = self.admin.get_json(f"/api/admin/datasets/{ds['id']}")
        dd = detail["dataset"]
        self.assertEqual({v["value"]: v["count"] for v in dd["key_values"]}, {"信息": 5, "后勤": 1})
        self.assertEqual(dd["authorized_users"], 0)
        user = self.login("keychange_user", "pass1234")
        st, summary = user.get_json("/api/portal/summary")
        self.assertEqual(summary["datasets"], [])
        st, data = user.get_json(f"/api/portal/datasets/{ds['id']}/rows")
        self.assertEqual(st, 403)

        st, data = self.admin.patch_json(f"/api/admin/datasets/{ds['id']}", {"key_column_name": "没有这一列"})
        self.assertEqual(st, 400)
        st, data = self.admin.patch_json(f"/api/admin/datasets/{ds['id']}", {"key_col": 99})
        self.assertEqual(st, 400)
        st, data = self.admin.patch_json(f"/api/admin/datasets/{ds['id']}", {"key_col": 5})
        self.assertEqual(st, 200, data)
        self.assertEqual(data["dataset"]["key_column"], "使用部门")


# ============================================================
# 权限、门户、按权限导出
# ============================================================
class PortalDownloadTest(BaseCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        admin = Client(cls.port)
        st, data = admin.post_json("/api/setup", {"username": "admin", "password": "admin123"})
        assert st == 200, data
        cls.admin = admin
        cls.ds = cls._create_dataset(admin)
        cls.other_ds = cls._create_dataset(admin, name="无关数据表", key="归属")
        cls._create_user(admin, "alice", perms=[{"dataset_id": cls.ds["id"], "values": ["信息科"]}])
        cls._create_user(admin, "bob", perms=[{"dataset_id": cls.ds["id"], "values": ["检验科", "后勤科"]}])
        cls._create_user(admin, "carol", perms=[{"dataset_id": cls.ds["id"], "all": True}])
        cls._create_user(admin, "dave", perms=[])

    @classmethod
    def _create_dataset(cls, admin, name="资产台账", key="使用部门"):
        payload = {"name": name, "filename": "资产台账.xlsx", "sheet_id": "1", "key_column_name": key, "snapshot": styled_snapshot()}
        st, data = admin.post_json("/api/admin/datasets", payload)
        assert st == 200, data
        return data["dataset"]

    @classmethod
    def _create_user(cls, admin, username, password="pass1234", perms=None):
        st, data = admin.post_json("/api/admin/users", {"username": username, "password": password, "role": "user", "display_name": username, "perms": perms or []})
        assert st == 200, data
        return data["user"]

    def test_01_invalid_permission_values_rejected(self):
        st, data = self.admin.post_json(
            "/api/admin/users",
            {"username": "badperm", "password": "pass1234", "role": "user", "perms": [{"dataset_id": self.ds["id"], "values": ["不存在部门"]}]},
        )
        self.assertEqual(st, 400)
        self.assertIn("不在该表", data["error"])
        st, data = self.admin.post_json(
            "/api/admin/users",
            {"username": "badperm", "password": "pass1234", "role": "user", "perms": [{"dataset_id": 9999, "values": ["信息科"]}]},
        )
        self.assertEqual(st, 400)

    def test_02_portal_summary_and_rows_permission_filtered(self):
        alice = self.login("alice", "pass1234")
        st, data = alice.get_json("/api/portal/summary")
        self.assertEqual(st, 200)
        self.assertEqual(len(data["datasets"]), 1)
        item = data["datasets"][0]
        self.assertEqual(item["name"], "资产台账")
        self.assertEqual(item["key_column"], "使用部门")
        self.assertEqual(item["matched_rows"], 3)
        self.assertEqual(item["total_rows"], 6)
        self.assertEqual(item["values"], [{"value": "信息科", "label": "信息科", "count": 3}])

        st, data = alice.get_json(f"/api/portal/datasets/{self.ds['id']}/rows?page=1&page_size=2")
        self.assertEqual(st, 200)
        self.assertEqual(data["columns"], ["归属", "资产编号", "资产名称", "原值", "入账日期", "使用部门", "备注", "合计"])
        self.assertEqual(data["total"], 3)
        self.assertEqual(data["allowed_total"], 3)
        self.assertEqual(data["page_size"], 2)
        self.assertEqual(len(data["rows"]), 2)
        self.assertEqual(data["rows"][0][1], "A001")
        self.assertEqual(data["rows"][1][1], "A002")
        st, data = alice.get_json(f"/api/portal/datasets/{self.ds['id']}/rows?page=2&page_size=2")
        self.assertEqual(len(data["rows"]), 1)
        self.assertEqual(data["rows"][0][1], "A005")
        # 搜索只在权限范围内
        st, data = alice.get_json(f"/api/portal/datasets/{self.ds['id']}/rows?search=A006")
        self.assertEqual(data["total"], 0)
        self.assertEqual(data["allowed_total"], 3)
        st, data = alice.get_json(f"/api/portal/datasets/{self.ds['id']}/rows?search={quote('交换')}")
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["rows"][0][1], "A005")

        # 越权表 / 多值 / 全部 / 无授权
        st, data = alice.get_json(f"/api/portal/datasets/{self.other_ds['id']}/rows")
        self.assertEqual(st, 403)
        st, ct, content, _ = alice.download(f"/api/portal/datasets/{self.other_ds['id']}/download?format=xlsx")
        self.assertEqual(st, 403)
        bob = self.login("bob", "pass1234")
        st, data = bob.get_json(f"/api/portal/datasets/{self.ds['id']}/rows?page_size=50")
        self.assertEqual([r[1] for r in data["rows"]], ["A003", "A004", "A006"])
        carol = self.login("carol", "pass1234")
        st, data = carol.get_json(f"/api/portal/datasets/{self.ds['id']}/rows?page_size=50")
        self.assertEqual(data["total"], 6)
        dave = self.login("dave", "pass1234")
        st, data = dave.get_json("/api/portal/summary")
        self.assertEqual(data["datasets"], [])
        st, data = dave.get_json(f"/api/portal/datasets/{self.ds['id']}/rows")
        self.assertEqual(st, 403)

        # 门户只能预览，不能访问管理端
        st, data = alice.get_json(f"/api/admin/datasets/{self.ds['id']}/workbook")
        self.assertEqual(st, 403)

    def test_03_download_xlsx_filtered_and_styled(self):
        alice = self.login("alice", "pass1234")
        st, ct, content, cd = alice.download(f"/api/portal/datasets/{self.ds['id']}/download?format=xlsx")
        self.assertEqual(st, 200)
        self.assertIn("spreadsheetml", ct)
        self.assertTrue(cd.startswith("attachment"))
        self.assertIn("filename*=UTF-8''", cd)
        wb = openpyxl.load_workbook(io.BytesIO(content))
        self.assertEqual(wb.sheetnames, ["资产台账"])
        ws = wb.active
        # 标题行 + 表头行 + 3 条授权行
        self.assertEqual(ws.max_row, 5)
        self.assertEqual(ws["A1"].value, "固定资产台账（2026年度）")
        self.assertTrue(ws["A1"].font.bold)
        self.assertEqual(str(ws["A1"].fill.fgColor.rgb)[-6:], "1F3A5F")
        self.assertEqual(str(ws["A1"].font.color.rgb)[-6:], "FFFFFF")
        self.assertIn("A1:H1", [str(r) for r in ws.merged_cells.ranges])
        # 表头样式与边框
        self.assertEqual(ws["F2"].value, "使用部门")
        self.assertTrue(ws["F2"].font.bold)
        self.assertEqual(str(ws["F2"].fill.fgColor.rgb)[-6:], "DCE6F1")
        self.assertEqual(ws["A2"].border.top.style, "thin")
        self.assertEqual(ws["A2"].border.right.style, "thin")
        # 只保留授权行，顺序与行号按原顺序重排
        self.assertEqual([ws.cell(row=r, column=2).value for r in (3, 4, 5)], ["A001", "A002", "A005"])
        self.assertEqual([ws.cell(row=r, column=6).value for r in (3, 4, 5)], ["信息科", "信息科", "信息科"])
        # 行高 / 列宽 / 冻结
        self.assertAlmostEqual(ws.row_dimensions[1].height, 25.5, places=1)
        self.assertAlmostEqual(ws.row_dimensions[2].height, 19.5, places=1)
        self.assertAlmostEqual(ws.column_dimensions["A"].width, 16.9, places=1)
        self.assertEqual(ws.freeze_panes, "A3")
        # 数值 / 日期 / 文本公式注入防护 / 公式保留
        self.assertEqual(ws["D3"].value, 95000)
        self.assertIsInstance(ws["E3"].value, date)
        self.assertEqual(ws["E3"].value, from_excel(45980))
        self.assertEqual(ws["G3"].value, "=cmd|' /C calc'!A0")
        self.assertEqual(ws["G3"].data_type, "s")
        self.assertEqual(ws["H3"].value, "=D3*2")
        self.assertEqual(ws["H3"].data_type, "f")
        # 单元格样式
        self.assertEqual(str(ws["G3"].fill.fgColor.rgb)[-6:], "FFF2CC")
        self.assertEqual(str(ws["G3"].font.color.rgb)[-6:], "C00000")

        # 非授权数据绝不能出现在文件里
        all_text = " ".join(str(c.value) for row in ws.iter_rows() for c in row if c.value is not None)
        for hidden in ("A003", "A004", "A006", "超声仪", "打印机", "电脑"):
            self.assertNotIn(hidden, all_text)

    def test_04_download_csv_filtered_and_guarded(self):
        bob = self.login("bob", "pass1234")
        st, ct, content, cd = bob.download(f"/api/portal/datasets/{self.ds['id']}/download?format=csv")
        self.assertEqual(st, 200)
        self.assertIn("text/csv", ct)
        self.assertIn(".csv", cd)
        self.assertTrue(content.startswith(b"\xef\xbb\xbf"))
        rows = list(csv.reader(io.StringIO(content.decode("utf-8-sig"))))
        self.assertEqual(rows[0][:6], ["归属", "资产编号", "资产名称", "原值", "入账日期", "使用部门"])
        self.assertEqual([r[1] for r in rows[1:]], ["A003", "A004", "A006"])
        self.assertEqual([r[5] for r in rows[1:]], ["检验科", "后勤科", "检验科"])
        self.assertEqual(rows[1][4], "2024-01-05")
        # alice 的导出里有以 = 开头的文本，CSV 需加 ' 前缀防公式注入
        alice = self.login("alice", "pass1234")
        st, ct, content, _ = alice.download(f"/api/portal/datasets/{self.ds['id']}/download?format=csv")
        arows = list(csv.reader(io.StringIO(content.decode("utf-8-sig"))))
        self.assertEqual(arows[1][6], "'=cmd|' /C calc'!A0")
        st, ct, content, _ = alice.download(f"/api/portal/datasets/{self.ds['id']}/download?format=pdf")
        self.assertEqual(st, 400)

    def test_05_download_logged(self):
        alice = self.login("alice", "pass1234")
        st, _, _, _ = alice.download(f"/api/portal/datasets/{self.ds['id']}/download?format=xlsx")
        self.assertEqual(st, 200)
        st, _, _, _ = alice.download(f"/api/portal/datasets/{self.ds['id']}/download?format=csv")
        self.assertEqual(st, 200)
        st, data = self.admin.get_json("/api/admin/downloads?limit=50")
        self.assertEqual(st, 200)
        mine = [d for d in data["downloads"] if d["username"] == "alice" and d["dataset_id"] == self.ds["id"]]
        self.assertGreaterEqual(len(mine), 2)
        recent = mine[0]
        self.assertEqual(recent["format"], "csv")
        self.assertEqual(recent["row_count"], 3)
        self.assertIn("信息科", recent["scope"])

    def test_06_admin_download_and_sheet_export(self):
        st, ct, content, cd = self.admin.download(f"/api/admin/datasets/{self.ds['id']}/download?format=xlsx")
        self.assertEqual(st, 200)
        wb = openpyxl.load_workbook(io.BytesIO(content))
        self.assertEqual(wb.sheetnames, ["资产台账", "说明"])
        self.assertEqual(wb.active.title, "资产台账")
        ws = wb["资产台账"]
        self.assertEqual(ws.max_row, 8)
        self.assertEqual([ws.cell(row=r, column=2).value for r in range(3, 9)], ["A001", "A002", "A003", "A004", "A005", "A006"])
        ws2 = wb["说明"]
        self.assertEqual(ws2["A1"].value, "说明")
        self.assertEqual(ws2["B4"].value, "v2")

        st, ct, content, cd = self.admin.download(f"/api/admin/datasets/{self.ds['id']}/download?format=xlsx&sheet_id=2")
        self.assertEqual(st, 200)
        wb = openpyxl.load_workbook(io.BytesIO(content))
        self.assertEqual(wb.sheetnames, ["说明"])
        self.assertIn(".xlsx", cd)

        st, ct, content, cd = self.admin.download(f"/api/admin/datasets/{self.ds['id']}/download?format=csv")
        self.assertEqual(st, 200)
        rows = list(csv.reader(io.StringIO(content.decode("utf-8-sig"))))
        self.assertEqual(len(rows), 7)
        self.assertEqual(rows[1][6], "'=cmd|' /C calc'!A0")

        st, _, _, _ = self.admin.download(f"/api/admin/datasets/{self.ds['id']}/download?format=xlsx&sheet_id=404")
        self.assertEqual(st, 400)

    def test_07_user_management_sessions_and_safeguards(self):
        admin = self.admin
        # 修改密码后其他会话失效，当前会话保留
        carol = self.login("carol", "pass1234")
        other = self.login("carol", "pass1234")
        st, data = carol.post_json("/api/me/password", {"old_password": "pass1234", "new_password": "newpass456"})
        self.assertEqual(st, 200, data)
        st, data = carol.get_json("/api/me")
        self.assertEqual(st, 200)
        st, data = other.get_json("/api/me")
        self.assertEqual(st, 401)
        st, data = carol.post_json("/api/me/password", {"old_password": "wrong", "new_password": "another123"})
        self.assertEqual(st, 400)

        # 停用账号：已登录会话立即失效、无法再登录
        dave = self.login("dave", "pass1234")
        st, users = admin.get_json("/api/admin/users")
        dave_id = next(u["id"] for u in users["users"] if u["username"] == "dave")
        st, data = admin.patch_json(f"/api/admin/users/{dave_id}", {"disabled": True})
        self.assertEqual(st, 200, data)
        st, data = dave.get_json("/api/me")
        self.assertEqual(st, 401)
        st, data = self.new_client().post_json("/api/login", {"username": "dave", "password": "pass1234"})
        self.assertEqual(st, 403)
        st, data = admin.patch_json(f"/api/admin/users/{dave_id}", {"disabled": False})
        self.assertEqual(st, 200)
        dave = self.login("dave", "pass1234")
        self.assertIsNotNone(dave.cookies.get("sg_session"))

        # 管理员保护：不能停用/删除自己，也不能删除/降级最后一个管理员
        st, me = admin.get_json("/api/me")
        admin_id = me["user"]["id"]
        st, data = admin.patch_json(f"/api/admin/users/{admin_id}", {"disabled": True})
        self.assertEqual(st, 400)
        st, data = admin.delete(f"/api/admin/users/{admin_id}")
        self.assertEqual(st, 400)
        st, data = admin.patch_json(f"/api/admin/users/{admin_id}", {"role": "user"})
        self.assertEqual(st, 400)
        # 修改普通用户授权
        st, data = admin.patch_json(f"/api/admin/users/{dave_id}", {"perms": [{"dataset_id": self.ds["id"], "values": ["后勤科"]}]})
        self.assertEqual(st, 200, data)
        self.assertEqual(data["user"]["perms"][0]["values"], ["后勤科"])
        st, data = dave.get_json(f"/api/portal/datasets/{self.ds['id']}/rows")
        self.assertEqual({r[1] for r in data["rows"]}, {"A004"})

    def test_08_values_endpoint(self):
        st, data = self.admin.get_json(f"/api/admin/datasets/{self.ds['id']}/values?limit=2")
        self.assertEqual(st, 200)
        self.assertEqual(data["key_column"], "使用部门")
        self.assertEqual(data["total"], 3)
        self.assertEqual(len(data["values"]), 2)
        self.assertEqual(data["values"][0]["value"], "信息科")
        self.assertEqual(data["values"][0]["count"], 3)
        st, data = self.admin.get_json(f"/api/admin/datasets/{self.ds['id']}/values?q={quote('后勤')}")
        self.assertEqual([v["value"] for v in data["values"]], ["后勤科"])


# ============================================================
# 操作日志（仅管理员可见）
# ============================================================
class AuditLogTest(BaseCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # 测试里会连续制造多次登录失败，放宽「每 IP 每分钟失败审计条数」限制，避免用例互相影响
        cls._old_per_ip = app_mod._LOGIN_AUDIT_PER_IP
        app_mod._LOGIN_AUDIT_PER_IP = 10000
        app_mod._login_fails.clear()
        app_mod._login_blocked_notified.clear()
        app_mod._login_audit_seen.clear()
        admin = Client(cls.port)
        st, data = admin.post_json("/api/setup", {"username": "admin", "password": "admin123", "display_name": "系统管理员"})
        assert st == 200, data
        cls.admin = admin

    @classmethod
    def tearDownClass(cls):
        app_mod._LOGIN_AUDIT_PER_IP = cls._old_per_ip
        super().tearDownClass()

    def _logs(self, client, query=""):
        st, data = client.get_json(f"/api/admin/audit-logs{query}")
        self.assertEqual(st, 200, data)
        return data

    def test_01_setup_login_logout_recorded(self):
        logs = self._logs(self.admin, "?action=setup")
        self.assertTrue(any(l["username"] == "admin" and l["action_label"] == "初始化系统" for l in logs["logs"]))

        # 登录成功
        admin2 = self.login("admin", "admin123")
        logs = self._logs(admin2, "?action=login")
        top = logs["logs"][0]
        self.assertEqual(top["username"], "admin")
        self.assertEqual(top["role"], "admin")
        self.assertEqual(top["action_label"], "登录成功")
        self.assertTrue(top["ip"])
        self.assertTrue(top["created_at"])

        # 登录失败：错误密码、不存在的用户都要留痕，且不记录密码明文
        c = self.new_client()
        st, _ = c.post_json("/api/login", {"username": "admin", "password": "wrong-pass"})
        self.assertEqual(st, 401)
        st, _ = c.post_json("/api/login", {"username": "nobody", "password": "whatever"})
        self.assertEqual(st, 401)
        logs = self._logs(admin2, "?action=login_failed")
        # 不存在的账号：用户名脱敏为前 2 位 + ***，避免把误填的密码明文写进日志
        self.assertEqual(logs["logs"][0]["username"], "no***")
        self.assertEqual(logs["logs"][0]["target"], "no***")
        self.assertIn("账号不存在", logs["logs"][0]["detail"])
        self.assertEqual(logs["logs"][0]["role"], "")
        # 已存在的账号：记录真实账号、角色与显示名，便于识别针对管理员的爆破
        self.assertEqual(logs["logs"][1]["username"], "admin")
        self.assertEqual(logs["logs"][1]["role"], "admin")
        self.assertEqual(logs["logs"][1]["display_name"], "系统管理员")
        self.assertIn("用户名或密码错误", logs["logs"][1]["detail"])
        for l in logs["logs"]:
            self.assertNotIn("wrong-pass", l["target"] + l["detail"])
            self.assertNotIn("whatever", l["target"] + l["detail"])

        # 退出登录
        st, _ = admin2.post_json("/api/logout", {})
        self.assertEqual(st, 200)
        logs = self._logs(self.admin, "?action=logout")
        self.assertTrue(any(l["username"] == "admin" for l in logs["logs"]))

    def test_02_only_admin_can_view(self):
        st, data = self.new_client().get_json("/api/admin/audit-logs")
        self.assertEqual(st, 401)

        self.create_user(self.admin, "alice", password="pass1234", perms=[])
        alice = self.login("alice", "pass1234")
        st, data = alice.get_json("/api/admin/audit-logs")
        self.assertEqual(st, 403)
        self.assertIn("管理员", data["error"])
        for q in ("?action=login", "?q=admin", "?page=1&page_size=10"):
            st, _ = alice.get_json(f"/api/admin/audit-logs{q}")
            self.assertEqual(st, 403, q)
        # 门户接口不返回日志
        st, data = alice.get_json("/api/portal/summary")
        self.assertEqual(st, 200)
        self.assertNotIn("logs", data)

    def test_03_admin_operations_recorded(self):
        ds = self.create_dataset(self.admin, name="日志测试表")
        logs = self._logs(self.admin, "?action=dataset_create")
        top = logs["logs"][0]
        self.assertEqual(top["target"], "数据表「日志测试表」")
        self.assertIn("权限列：使用部门", top["detail"])
        self.assertEqual(top["role"], "admin")

        # 修改数据表：重命名 + 换权限列
        st, data = self.admin.patch_json(f"/api/admin/datasets/{ds['id']}", {"name": "日志测试表2", "key_column_name": "归属"})
        self.assertEqual(st, 200, data)
        logs = self._logs(self.admin, "?action=dataset_update")
        top = logs["logs"][0]
        self.assertEqual(top["target"], "数据表「日志测试表2」")
        self.assertIn("名称由「日志测试表」改为「日志测试表2」", top["detail"])
        self.assertIn("权限列由「使用部门」改为「归属」", top["detail"])
        self.assertIn("清空", top["detail"])

        # 保存在线表格
        st, data = self.admin.put_json(f"/api/admin/datasets/{ds['id']}/workbook", {"snapshot": styled_snapshot()})
        self.assertEqual(st, 200, data)
        logs = self._logs(self.admin, "?action=dataset_save")
        self.assertEqual(logs["logs"][0]["target"], "数据表「日志测试表2」")
        self.assertIn("在线编辑保存", logs["logs"][0]["detail"])

        # 创建 / 修改 / 删除账号（日志中不得出现密码）
        u = self.create_user(self.admin, "bob", password="bob-secret-1", perms=[{"dataset_id": ds["id"], "values": ["信息"]}])
        logs = self._logs(self.admin, "?action=user_create")
        top = logs["logs"][0]
        self.assertEqual(top["target"], "账号「bob」")
        self.assertIn("普通成员", top["detail"])
        self.assertIn("信息", top["detail"])
        self.assertNotIn("bob-secret-1", top["target"] + top["detail"])

        st, data = self.admin.patch_json(
            f"/api/admin/users/{u['id']}",
            {"display_name": "鲍勃", "disabled": True, "password": "new-secret-2", "perms": [{"dataset_id": ds["id"], "values": ["后勤"]}]},
        )
        self.assertEqual(st, 200, data)
        logs = self._logs(self.admin, "?action=user_update")
        top = logs["logs"][0]
        self.assertEqual(top["target"], "账号「bob」")
        for piece in ("显示名称改为「鲍勃」", "停用账号", "重置登录密码", "后勤"):
            self.assertIn(piece, top["detail"])
        self.assertNotIn("new-secret-2", top["target"] + top["detail"])

        st, data = self.admin.delete(f"/api/admin/users/{u['id']}")
        self.assertEqual(st, 200, data)
        logs = self._logs(self.admin, "?action=user_delete")
        self.assertEqual(logs["logs"][0]["target"], "账号「bob」")

        # 删除数据表
        st, data = self.admin.delete(f"/api/admin/datasets/{ds['id']}")
        self.assertEqual(st, 200, data)
        logs = self._logs(self.admin, "?action=dataset_delete")
        self.assertEqual(logs["logs"][0]["target"], "数据表「日志测试表2」")
        self.assertIn("删除数据表", logs["logs"][0]["detail"])

    def test_04_downloads_recorded(self):
        ds = self.create_dataset(self.admin, name="下载留痕表")
        self.create_user(self.admin, "carol", password="pass1234", perms=[{"dataset_id": ds["id"], "values": ["信息科"]}])
        carol = self.login("carol", "pass1234")

        st, ct, data, _ = carol.download(f"/api/portal/datasets/{ds['id']}/download?format=csv")
        self.assertEqual(st, 200)
        data = self._logs(self.admin, "?action=data_download&q=carol")
        top = data["logs"][0]
        self.assertEqual(top["username"], "carol")
        self.assertEqual(top["role"], "user")
        self.assertEqual(top["target"], "数据表「下载留痕表」")
        self.assertIn("CSV", top["detail"])
        self.assertIn("3 行", top["detail"])

        # 管理员导出全表
        st, ct, data, _ = self.admin.download(f"/api/admin/datasets/{ds['id']}/download?format=csv")
        self.assertEqual(st, 200)
        data = self._logs(self.admin, "?action=data_download&q=" + quote("管理员导出全表"))
        self.assertGreaterEqual(data["total"], 1)
        self.assertEqual(data["logs"][0]["username"], "admin")
        self.assertIn("管理员导出全表", data["logs"][0]["detail"])

    def test_05_filters_search_and_pagination(self):
        # 操作类型统计
        data = self._logs(self.admin, "?page=1&page_size=2")
        self.assertEqual(len(data["logs"]), 2)
        self.assertGreater(data["total"], 2)
        self.assertGreaterEqual(len(data["actions"]), 3)
        act = {a["action"]: a for a in data["actions"]}
        self.assertIn("login", act)
        self.assertGreaterEqual(act["login"]["count"], 1)
        self.assertTrue(act["login"]["label"])

        # 分页：第二页与第一页不重复
        page2 = self._logs(self.admin, "?page=2&page_size=2")
        self.assertEqual(page2["page"], 2)
        self.assertEqual(len(page2["logs"]), 2)
        ids1 = {l["id"] for l in data["logs"]}
        ids2 = {l["id"] for l in page2["logs"]}
        self.assertFalse(ids1 & ids2)
        # 越界页返回空列表但 total 不变
        empty = self._logs(self.admin, "?page=9999&page_size=50")
        self.assertEqual(empty["logs"], [])
        self.assertEqual(empty["total"], data["total"])

        # 关键词搜索：按操作人、对象、IP
        data = self._logs(self.admin, "?q=carol")
        self.assertTrue(data["total"] >= 1)
        self.assertTrue(all("carol" in (l["username"] + l["display_name"] + l["target"] + l["detail"]) for l in data["logs"]))
        data = self._logs(self.admin, f"?q={quote('日志测试表2')}")
        self.assertGreaterEqual(data["total"], 1)
        data = self._logs(self.admin, "?q=127.0.0.1")
        self.assertGreaterEqual(data["total"], 1)

        # LIKE 通配符按字面量处理，不会把 % 当通配符
        data = self._logs(self.admin, "?q=%25")
        self.assertEqual(data["total"], 0)
        data = self._logs(self.admin, "?q=_")
        self.assertEqual(data["total"], 0)

        # 组合条件：类型 + 关键词（不存在的账号在日志里已脱敏为 no***）
        data = self._logs(self.admin, "?action=login_failed&q=" + quote("no***"))
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["logs"][0]["action"], "login_failed")
        self.assertEqual(data["logs"][0]["action_label"], "登录失败")

        # 不存在的操作类型返回空
        data = self._logs(self.admin, "?action=no_such_action")
        self.assertEqual(data["total"], 0)


    def test_06_login_failed_masking_throttle_and_429(self):
        # 已存在账号输错密码：记录真实账号与角色
        c = self.new_client()
        st, _ = c.post_json("/api/login", {"username": "alice", "password": "wrong-pw"})
        self.assertEqual(st, 401)
        logs = self._logs(self.admin, "?action=login_failed&q=alice")
        top = logs["logs"][0]
        self.assertEqual(top["username"], "alice")
        self.assertEqual(top["role"], "user")
        self.assertIn("密码不正确", top["detail"])

        # 把密码误填进用户名框（超长/含空格等）：日志里只留脱敏后的前缀
        st, _ = c.post_json("/api/login", {"username": "My Secret Passw0rd!", "password": "x"})
        self.assertEqual(st, 401)
        logs = self._logs(self.admin, "?action=login_failed")
        self.assertEqual(logs["logs"][0]["username"], "My***")
        self.assertNotIn("Secret", logs["logs"][0]["target"] + logs["logs"][0]["detail"])

        # 同一账号连续失败 5 次后被限流（429）：限流事件只记录一次，不随每次请求刷屏
        self.create_user(self.admin, "locky", password="right-pass")
        c2 = self.new_client()
        for _ in range(5):
            st, _ = c2.post_json("/api/login", {"username": "locky", "password": "bad-pass"})
            self.assertEqual(st, 401)
        st, data = c2.post_json("/api/login", {"username": "locky", "password": "bad-pass"})
        self.assertEqual(st, 429)
        st, data = c2.post_json("/api/login", {"username": "locky", "password": "bad-pass"})
        self.assertEqual(st, 429)
        logs = self._logs(self.admin, "?action=login_failed&q=locky")
        self.assertEqual(logs["total"], 6)  # 5 次失败 + 1 次限流提示
        self.assertIn("临时限制登录", logs["logs"][0]["detail"])
        self.assertEqual(logs["logs"][0]["username"], "locky")
        self.assertEqual(logs["logs"][0]["role"], "user")
        app_mod._login_fails.pop("locky", None)
        app_mod._login_blocked_notified.discard("locky")

    def test_07_client_ip_trust_and_spoof(self):
        # 默认信任本机回环上的反向代理：X-Real-IP 生效
        c = self.new_client()
        st, _ = c.post_json("/api/login", {"username": "ipcheck1", "password": "x"},
                            headers={"X-Real-IP": "203.0.113.9", "X-Forwarded-For": "1.2.3.4"})
        self.assertEqual(st, 401)
        logs = self._logs(self.admin, "?action=login_failed&q=203.0.113.9")
        self.assertEqual(logs["total"], 1)
        self.assertEqual(logs["logs"][0]["ip"], "203.0.113.9")

        # 没有 X-Real-IP 时取 X-Forwarded-For 的最后一段（由代理追加的真实来源）
        st, _ = c.post_json("/api/login", {"username": "ipcheck2", "password": "x"},
                            headers={"X-Forwarded-For": "1.2.3.4, 198.51.100.7"})
        self.assertEqual(st, 401)
        logs = self._logs(self.admin, "?action=login_failed&q=198.51.100.7")
        self.assertEqual(logs["total"], 1)
        self.assertEqual(logs["logs"][0]["ip"], "198.51.100.7")

        # 直连方不是受信任代理时，伪造的 X-Real-IP / X-Forwarded-For 一律忽略，只记录 REMOTE_ADDR
        old = os.environ.get("TRUSTED_PROXIES")
        os.environ["TRUSTED_PROXIES"] = "10.9.9.9"
        try:
            st, _ = c.post_json("/api/login", {"username": "ipcheck3", "password": "x"},
                                headers={"X-Real-IP": "5.6.7.8", "X-Forwarded-For": "9.9.9.9"})
            self.assertEqual(st, 401)
            logs = self._logs(self.admin, "?action=login_failed&q=127.0.0.1")
            self.assertGreaterEqual(logs["total"], 1)
            top = logs["logs"][0]  # 最新一条就是刚才这次
            self.assertEqual(top["ip"], "127.0.0.1")
            self.assertEqual(top["username"], "ip***")  # 未知账号已脱敏
            self.assertEqual(self._logs(self.admin, "?q=5.6.7.8")["total"], 0)
            self.assertEqual(self._logs(self.admin, "?q=9.9.9.9")["total"], 0)
        finally:
            if old is None:
                os.environ.pop("TRUSTED_PROXIES", None)
            else:
                os.environ["TRUSTED_PROXIES"] = old

    def test_08_search_by_label_and_literal_wildcards(self):
        # 可以按操作标签搜索（如「创建账号」），也支持按账号 / IP
        data = self._logs(self.admin, "?q=" + quote("创建账号"))
        self.assertGreaterEqual(data["total"], 1)
        self.assertTrue(all(l["action"] == "user_create" for l in data["logs"]))

        # 含 LIKE 通配符的数据表名：% 与 _ 按字面量匹配，不会把整表都搜出来
        ds = self.create_dataset(self.admin, name="测试_100%表")
        data = self._logs(self.admin, "?q=" + quote("测试_100%表"))
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["logs"][0]["target"], "数据表「测试_100%表」")
        data = self._logs(self.admin, "?q=" + quote("测试_100"))
        self.assertEqual(data["total"], 1)
        data = self._logs(self.admin, "?q=" + quote("测试X100"))
        self.assertEqual(data["total"], 0)
        data = self._logs(self.admin, "?q=" + quote("%"))
        self.assertGreaterEqual(data["total"], 1)
        self.assertTrue(all("%" in (l["username"] + l["display_name"] + l["target"] + l["detail"] + l["ip"] + l["action_label"]) for l in data["logs"]))
        st, _ = self.admin.delete(f"/api/admin/datasets/{ds['id']}")
        self.assertEqual(st, 200)

    def test_09_pagination_params_clamped(self):
        # 非法/越界参数回退到安全默认值
        data = self._logs(self.admin, "?page=abc&page_size=xyz")
        self.assertEqual(data["page"], 1)
        self.assertEqual(data["page_size"], 50)
        data = self._logs(self.admin, "?page=-3&page_size=0")
        self.assertEqual(data["page"], 1)
        self.assertEqual(data["page_size"], 1)
        self.assertEqual(len(data["logs"]), 1)
        data = self._logs(self.admin, "?page=1&page_size=99999")
        self.assertEqual(data["page_size"], 200)
        data = self._logs(self.admin, "?page=1&page_size=1")
        self.assertEqual(len(data["logs"]), 1)
        self.assertTrue(len(data["actions"]) >= 1)

    def test_99_retention_cap(self):
        # 超过上限时自动裁剪最旧记录（把上限临时改小以验证）
        old = app_mod.AUDIT_MAX_ROWS
        app_mod.AUDIT_MAX_ROWS = 5
        try:
            c = self.new_client()
            for i in range(8):
                st, _ = c.post_json("/api/login", {"username": f"cap{i}", "password": "x"})
                self.assertEqual(st, 401)
            conn = db.get_db()
            try:
                total = conn.execute("SELECT COUNT(*) AS c FROM audit_logs").fetchone()["c"]
                newest = conn.execute("SELECT action FROM audit_logs ORDER BY id DESC LIMIT 1").fetchone()["action"]
            finally:
                conn.close()
            self.assertEqual(total, 5)
            self.assertEqual(newest, "login_failed")
            data = self._logs(self.admin, "?page=1&page_size=50")
            self.assertEqual(data["total"], 5)
            self.assertEqual(len(data["logs"]), 5)
        finally:
            app_mod.AUDIT_MAX_ROWS = old


if __name__ == "__main__":
    unittest.main(verbosity=2)
