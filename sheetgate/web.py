"""极简 WSGI 工具层：请求/响应封装、multipart 解析、多线程服务器。"""
from __future__ import annotations

import json
import os
import re
from http.cookies import SimpleCookie
from socketserver import ThreadingMixIn
from urllib.parse import parse_qs, quote
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server as _make_server

from email.parser import BytesParser
from email.policy import default as email_policy


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


class Response:
    def __init__(self, status: int = 200, body: bytes = b"", headers: dict | None = None, content_type: str = "text/plain; charset=utf-8"):
        self.status = status
        self.body = body
        self.headers = dict(headers or {})
        self.headers.setdefault("Content-Type", content_type)


def json_response(obj, status: int = 200, headers: dict | None = None) -> Response:
    body = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    h = {"Cache-Control": "no-store"}
    if headers:
        h.update(headers)
    return Response(status=status, body=body, headers=h, content_type="application/json; charset=utf-8")


def error_response(status: int, message: str) -> Response:
    return json_response({"error": message}, status=status)


def file_response(data: bytes, filename: str, content_type: str) -> Response:
    ascii_fallback = re.sub(r"[^A-Za-z0-9._-]", "_", filename) or "download"
    disposition = f"attachment; filename=\"{ascii_fallback}\"; filename*=UTF-8''{quote(filename)}"
    return Response(
        status=200,
        body=data,
        headers={
            "Content-Disposition": disposition,
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
        content_type=content_type,
    )


class Request:
    def __init__(self, environ):
        self.environ = environ
        self.method = (environ.get("REQUEST_METHOD") or "GET").upper()
        self.path = environ.get("PATH_INFO") or "/"
        raw_qs = environ.get("QUERY_STRING") or ""
        self.query = parse_qs(raw_qs, keep_blank_values=True)
        self.headers = {}
        for k, v in environ.items():
            if k.startswith("HTTP_"):
                self.headers[k[5:].lower().replace("_", "-")] = v
        if environ.get("CONTENT_TYPE"):
            self.headers["content-type"] = environ["CONTENT_TYPE"]
        if environ.get("CONTENT_LENGTH"):
            self.headers["content-length"] = environ["CONTENT_LENGTH"]
        self.cookies = SimpleCookie()
        if self.headers.get("cookie"):
            try:
                self.cookies.load(self.headers["cookie"])
            except Exception:
                pass
        self._body = None
        self.content_length = 0
        try:
            self.content_length = int(self.headers.get("content-length") or 0)
        except ValueError:
            self.content_length = 0
        # 由 dispatcher 注入
        self.conn = None
        self.user = None

    def q(self, name: str, default: str = "") -> str:
        vals = self.query.get(name)
        return vals[0] if vals else default

    def cookie(self, name: str) -> str | None:
        m = self.cookies.get(name)
        return m.value if m else None

    def body_bytes(self, max_bytes: int) -> bytes:
        if self._body is not None:
            return self._body
        if self.content_length > max_bytes:
            raise ApiError(413, "上传内容过大")
        stream = self.environ.get("wsgi.input")
        if stream is None:
            self._body = b""
            return self._body
        remaining = self.content_length
        chunks = []
        while remaining > 0:
            chunk = stream.read(min(remaining, 1 << 20))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        self._body = b"".join(chunks)
        return self._body

    def json(self, max_bytes: int = 1024 * 1024) -> dict:
        raw = self.body_bytes(max_bytes)
        if not raw:
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            raise ApiError(400, "请求内容不是有效的 JSON")
        if not isinstance(data, dict):
            raise ApiError(400, "请求内容格式不正确")
        return data

    def wants_json(self) -> bool:
        return self.path.startswith("/api/")

    def multipart(self, max_bytes: int) -> tuple[dict, dict]:
        """返回 (fields, files)。files[name] = {filename, content_type, data}"""
        raw = self.body_bytes(max_bytes)
        ctype = self.headers.get("content-type", "")
        if "multipart/form-data" not in ctype.lower():
            raise ApiError(400, "请使用表单方式上传文件")
        header = f"Content-Type: {ctype}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8", "surrogateescape")
        try:
            msg = BytesParser(policy=email_policy).parsebytes(header + raw)
        except Exception:
            raise ApiError(400, "上传内容解析失败")
        fields: dict = {}
        files: dict = {}
        if not msg.is_multipart():
            raise ApiError(400, "上传内容解析失败")
        for part in msg.iter_parts():
            name = part.get_param("name", header="content-disposition")
            if not name:
                continue
            filename = part.get_filename()
            payload = part.get_payload(decode=True) or b""
            if filename is not None:
                filename = _clean_filename(filename)
                files[name] = {
                    "filename": filename,
                    "content_type": part.get_content_type(),
                    "data": payload,
                }
            else:
                charset = part.get_content_charset() or "utf-8"
                try:
                    fields[name] = payload.decode(charset, "replace")
                except Exception:
                    fields[name] = payload.decode("utf-8", "replace")
        return fields, files


def _clean_filename(name: str) -> str:
    # 邮件头解析器可能把未编码的 UTF-8 文件名字节装进 surrogateescape
    try:
        name = name.encode("utf-8", "surrogateescape").decode("utf-8", "replace")
    except Exception:
        pass
    name = name.replace("\\", "/")
    name = os.path.basename(name)
    name = re.sub(r"[\x00-\x1f]", "", name).strip()
    return name[:120] or "未命名文件"


class QuietHandler(WSGIRequestHandler):
    def log_message(self, format, *args):  # noqa: A002
        if os.environ.get("SHEETGATE_ACCESS_LOG"):
            super().log_message(format, *args)


class _ThreadingWSGIServer(ThreadingMixIn, WSGIServer):
    daemon_threads = True
    allow_reuse_address = True


def make_server(host: str, port: int, wsgi_app):
    return _make_server(host, port, wsgi_app, server_class=_ThreadingWSGIServer, handler_class=QuietHandler)
