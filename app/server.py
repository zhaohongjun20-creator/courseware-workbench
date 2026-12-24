"""Zero-dependency local HTTP server for Courseware Workbench."""

from __future__ import annotations

import argparse
import json
import mimetypes
import re
import threading
import urllib.parse
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from app.exporter import export_markdown, export_standalone_html
from app.storage import WorkbenchStorage

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"
DEFAULT_DATA_DIR = BASE_DIR / "data"


def parse_multipart_form_data(content_type: str, body: bytes) -> tuple[dict[str, str], list[tuple[str, bytes]]]:
    """Pure-Python binary multipart/form-data parser (Python 3.13 compatible, UTF-8 safe)."""
    m = re.search(r'boundary=(?:"([^"]+)"|([^;\s]+))', content_type, flags=re.IGNORECASE)
    if not m:
        raise ValueError("缺少 multipart boundary")
    boundary = (m.group(1) or m.group(2)).encode("latin-1")
    delimiter = b"--" + boundary

    fields: dict[str, str] = {}
    files: list[tuple[str, bytes]] = []

    parts = body.split(delimiter)
    for part in parts[1:]:
        if part.startswith(b"--"):
            break
        if part.startswith(b"\r\n"):
            part = part[2:]
        if part.endswith(b"\r\n"):
            part = part[:-2]
        sep_idx = part.find(b"\r\n\r\n")
        if sep_idx == -1:
            continue
        raw_headers = part[:sep_idx].decode("utf-8", errors="replace")
        payload = part[sep_idx + 4 :]

        disp_match = re.search(r"Content-Disposition:\s*form-data;([^\r\n]+)", raw_headers, flags=re.IGNORECASE)
        if not disp_match:
            continue
        params = disp_match.group(1)
        name_m = re.search(r'name="([^"]+)"', params)
        if not name_m:
            continue
        field_name = name_m.group(1)

        filename_star_m = re.search(r"filename\*=UTF-8''([^;\r\n]+)", params, flags=re.IGNORECASE)
        filename_m = re.search(r'filename="([^"]*)"', params)
        filename = ""
        if filename_star_m:
            filename = urllib.parse.unquote(filename_star_m.group(1))
        elif filename_m:
            filename = filename_m.group(1)

        if filename:
            files.append((filename, payload))
        else:
            fields[field_name] = payload.decode("utf-8", errors="replace")

    return fields, files


def create_handler_class(storage: WorkbenchStorage, static_dir: Path = STATIC_DIR):
    class WorkbenchHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            # Keep terminal clean unless debugging.
            pass

        def _send_bytes(self, status: int, data: bytes, content_type: str, extra_headers: dict[str, str] | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def _send_json(self, status: int, obj: Any) -> None:
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self._send_bytes(status, raw, "application/json; charset=utf-8")

        def _read_body(self, max_bytes: int = 80 * 1024 * 1024) -> bytes:
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length > max_bytes:
                raise ValueError(f"上传体积超过限制（最大 {max_bytes // (1024 * 1024)} MB）")
            return self.rfile.read(length) if length > 0 else b""

        def _read_json_body(self) -> dict[str, Any]:
            body = self._read_body()
            if not body:
                return {}
            data = json.loads(body.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("请求体必须是 JSON 对象")
            return data

        def do_GET(self) -> None:
            parsed_url = urllib.parse.urlparse(self.path)
            path = parsed_url.path
            query = urllib.parse.parse_qs(parsed_url.query)

            try:
                if path == "/api/health":
                    self._send_json(HTTPStatus.OK, {"status": "ok"})
                    return

                if path == "/api/jobs":
                    self._send_json(HTTPStatus.OK, {"jobs": storage.list_jobs()})
                    return

                if path == "/api/settings":
                    self._send_json(HTTPStatus.OK, storage.get_settings(masked=True))
                    return

                m_export = re.fullmatch(r"/api/jobs/([^/]+)/export", path)
                if m_export:
                    job = storage.get_job(m_export.group(1))
                    fmt = (query.get("format", ["md"])[0] or "md").lower()
                    safe_title = re.sub(r'[<>:"/\\|?*]', "_", job["study_pack"].get("course_title") or "study_pack")
                    if fmt == "html":
                        html_str = export_standalone_html(job["study_pack"], job["parsed"])
                        disp = f"attachment; filename*=UTF-8''{urllib.parse.quote(safe_title + '_复习网页.html')}"
                        self._send_bytes(
                            HTTPStatus.OK,
                            html_str.encode("utf-8"),
                            "text/html; charset=utf-8",
                            {"Content-Disposition": disp},
                        )
                    elif fmt == "json":
                        json_bytes = json.dumps(job["study_pack"], ensure_ascii=False, indent=2).encode("utf-8")
                        disp = f"attachment; filename*=UTF-8''{urllib.parse.quote(safe_title + '_study_pack.json')}"
                        self._send_bytes(
                            HTTPStatus.OK,
                            json_bytes,
                            "application/json; charset=utf-8",
                            {"Content-Disposition": disp},
                        )
                    else:
                        md_str = export_markdown(job["study_pack"], job["parsed"])
                        disp = f"attachment; filename*=UTF-8''{urllib.parse.quote(safe_title + '_笔记.md')}"
                        self._send_bytes(
                            HTTPStatus.OK,
                            md_str.encode("utf-8"),
                            "text/markdown; charset=utf-8",
                            {"Content-Disposition": disp},
                        )
                    return

                m_job = re.fullmatch(r"/api/jobs/([^/]+)", path)
                if m_job:
                    self._send_json(HTTPStatus.OK, storage.get_job(m_job.group(1)))
                    return

                m_thumb = re.fullmatch(r"/jobs/([^/]+)/thumbs/(.+)", path)
                if m_thumb:
                    thumb_path = storage.resolve_thumbnail(m_thumb.group(1), urllib.parse.unquote(m_thumb.group(2)))
                    self._send_bytes(HTTPStatus.OK, thumb_path.read_bytes(), "image/png")
                    return

                # Static files
                if path == "/" or path == "/index.html":
                    target = static_dir / "index.html"
                elif path.startswith("/static/"):
                    rel = path[len("/static/") :]
                    target = (static_dir / rel).resolve()
                    if static_dir.resolve() not in target.parents:
                        self._send_json(HTTPStatus.FORBIDDEN, {"error": "禁止访问"})
                        return
                else:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "未找到路径"})
                    return

                if not target.exists() or not target.is_file():
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "静态文件不存在"})
                    return
                mime, _ = mimetypes.guess_type(str(target))
                if mime and mime.startswith(("text/", "application/javascript")):
                    mime = f"{mime}; charset=utf-8"
                self._send_bytes(HTTPStatus.OK, target.read_bytes(), mime or "application/octet-stream")
            except FileNotFoundError as exc:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

        def do_POST(self) -> None:
            parsed_url = urllib.parse.urlparse(self.path)
            path = parsed_url.path

            try:
                if path == "/api/demo":
                    job = storage.create_demo_job()
                    self._send_json(HTTPStatus.CREATED, job)
                    return

                if path == "/api/settings":
                    payload = self._read_json_body()
                    saved = storage.save_settings(payload)
                    self._send_json(HTTPStatus.OK, saved)
                    return

                if path == "/api/jobs":
                    ctype = self.headers.get("Content-Type", "")
                    if "multipart/form-data" not in ctype.lower():
                        raise ValueError("上传课件必须使用 multipart/form-data")
                    body = self._read_body()
                    fields, files = parse_multipart_form_data(ctype, body)
                    job = storage.create_job_from_uploads(
                        uploaded_files=files,
                        title=fields.get("title", ""),
                        mode=fields.get("mode", "auto"),
                        custom_focus=fields.get("custom_focus", ""),
                    )
                    self._send_json(HTTPStatus.CREATED, job)
                    return

                m_gen = re.fullmatch(r"/api/jobs/([^/]+)/generate", path)
                if m_gen:
                    payload = self._read_json_body()
                    job = storage.regenerate_job(
                        m_gen.group(1),
                        mode=str(payload.get("mode") or "llm"),
                        custom_focus=str(payload.get("custom_focus") or ""),
                    )
                    self._send_json(HTTPStatus.OK, job)
                    return

                m_import = re.fullmatch(r"/api/jobs/([^/]+)/import", path)
                if m_import:
                    payload = self._read_json_body()
                    raw_pack = payload.get("study_pack") if "study_pack" in payload else payload
                    job = storage.import_study_pack(m_import.group(1), raw_pack)
                    self._send_json(HTTPStatus.OK, job)
                    return

                self._send_json(HTTPStatus.NOT_FOUND, {"error": "未找到接口"})
            except FileNotFoundError as exc:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
            except (ValueError, json.JSONDecodeError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

        def do_DELETE(self) -> None:
            parsed_url = urllib.parse.urlparse(self.path)
            path = parsed_url.path
            try:
                m_job = re.fullmatch(r"/api/jobs/([^/]+)", path)
                if m_job:
                    storage.delete_job(m_job.group(1))
                    self._send_json(HTTPStatus.OK, {"deleted": m_job.group(1)})
                    return
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "未找到接口"})
            except FileNotFoundError as exc:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})

    return WorkbenchHandler


def create_server(host: str = "127.0.0.1", port: int = 8765, data_dir: Path = DEFAULT_DATA_DIR) -> ThreadingHTTPServer:
    storage = WorkbenchStorage(data_dir)
    handler = create_handler_class(storage, STATIC_DIR)
    return ThreadingHTTPServer((host, port), handler)


def main() -> None:
    parser = argparse.ArgumentParser(description="课件一键总结本地工作台")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--open", action="store_true", help="启动后自动打开浏览器")
    args = parser.parse_args()

    httpd = create_server(args.host, args.port)
    url = f"http://{args.host}:{args.port}"
    print(f"[课件工作台] 已启动：{url}")
    print("[课件工作台] 按 Ctrl+C 停止服务")
    if args.open:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n[课件工作台] 已停止。")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
