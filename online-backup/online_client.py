"""线上实例的最小 HTTP 客户端（仅标准库）。

线上站点（WorkBuddy 托管）要求先访问带 ?sharecode=... 的页面拿到平台 Cookie（__wb_rsc），
之后登录拿到的 sg_session 会话 Cookie 与它一起由 CookieJar 自动携带。
"""
from __future__ import annotations

import http.cookiejar
import json
import sys
import urllib.error
import urllib.parse
import urllib.request


class Client:
    def __init__(self, base_url: str, timeout: int = 120):
        parts = urllib.parse.urlsplit(base_url.strip())
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise SystemExit(f"网址格式不正确：{base_url!r}（应形如 https://xxx.app.workbuddy.host/?sharecode=...）")
        self.origin = f"{parts.scheme}://{parts.netloc}"
        self.query = parts.query
        self.timeout = timeout
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    # ---- 底层 ----
    def request(self, method: str, path: str, body: dict | None = None, timeout: int | None = None) -> tuple[int, bytes]:
        url = self.origin + path
        data = None
        headers = {
            "X-Requested-With": "XMLHttpRequest",
            "Accept": "application/json",
            "User-Agent": "sheetgate-online-tool/1.0",
        }
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self.opener.open(req, timeout=timeout or self.timeout) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read()
        except urllib.error.URLError as exc:
            raise SystemExit(f"无法连接 {self.origin}：{exc.reason}")

    def api(self, method: str, path: str, body: dict | None = None, ok=(200,), timeout: int | None = None):
        st, raw = self.request(method, path, body, timeout=timeout)
        if st not in ok:
            try:
                msg = json.loads(raw.decode("utf-8")).get("error") or raw.decode("utf-8", "replace")[:300]
            except Exception:
                msg = raw.decode("utf-8", "replace")[:300]
            raise ApiFail(st, msg)
        if not raw:
            return {}
        try:
            return json.loads(raw.decode("utf-8"))
        except ValueError:
            raise SystemExit(f"{method} {path} 返回的不是 JSON（HTTP {st}）：{raw[:200]!r}")

    # ---- 高层 ----
    def warmup(self) -> None:
        """访问首页（带 sharecode）获取平台 Cookie。"""
        path = "/" + (("?" + self.query) if self.query else "")
        st, raw = self.request("GET", path)
        if st != 200:
            raise SystemExit(f"打开首页失败：HTTP {st}（sharecode 是否正确、应用是否在线？）{raw[:160]!r}")

    def status(self) -> dict:
        return self.api("GET", "/api/status")

    def login(self, username: str, password: str) -> dict:
        d = self.api("POST", "/api/login", {"username": username, "password": password})
        return d["user"]

    def setup(self, username: str, password: str, display_name: str) -> dict:
        d = self.api("POST", "/api/setup", {"username": username, "password": password, "display_name": display_name})
        return d["user"]

    def me(self) -> dict:
        return self.api("GET", "/api/me")["user"]


class ApiFail(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(f"HTTP {status}：{message}")
        self.status = status
        self.message = message


def die(msg: str) -> None:
    print(msg, file=sys.stderr)
    sys.exit(1)
