"""
Local HTTP API & Media Streaming Server for Lyric Video Maker by Shawn.

Uses only Python standard library (http.server, tkinter, mimetypes, json)
so the application requires zero third-party pip packages and is easy to
read, debug, and extend by any developer or AI assistant.

API Endpoints:
- GET  /                     -> web/index.html
- GET  /static/<file>        -> web/<file>
- GET  /api/system           -> app info, available encoders, presets, fonts
- GET  /api/media?path=...   -> streams local video/image/audio with HTTP Range (206) support
- GET  /api/font?id=...      -> serves a system or custom font file for HTML5 @font-face
- POST /api/dialog/open      -> opens native Windows file picker (background / audio / lrc / font)
- POST /api/dialog/save      -> opens native Windows save-as dialog for output video
- POST /api/probe            -> probes a media file path with ffprobe
- POST /api/lrc/parse        -> parses an LRC file path or raw text
- POST /api/render/start     -> starts an asynchronous FFmpeg render job
- GET  /api/render/status    -> polls render job progress (?job_id=...)
- POST /api/render/cancel    -> cancels a running render job
- POST /api/open-folder      -> opens Windows Explorer highlighting a file
- POST /api/shutdown         -> gracefully shuts down the local server
"""

from __future__ import annotations

import json
import mimetypes
import os
import subprocess
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import tkinter as tk
from tkinter import filedialog

from .config import (
    ALLOWED_AUDIO_BITRATES,
    ALLOWED_FPS,
    ALLOWED_SAMPLE_RATES,
    APP_NAME,
    APP_VERSION,
    ASPECT_RATIOS,
    AUDIO_CODECS,
    AUDIO_EXTENSIONS,
    FONT_EXTENSIONS,
    IMAGE_EXTENSIONS,
    LYRIC_EXTENSIONS,
    RESOLUTION_TIERS,
    VIDEO_EXTENSIONS,
    VIDEO_QUALITY_PRESETS,
    WEB_DIR,
)
from .ffmpeg_engine import RenderManager, detect_available_encoders, probe_media
from .font_manager import FontManager
from .lrc_parser import parse_lrc_file, parse_lrc_text

# Ensure common media/font MIME types are registered on Windows
mimetypes.add_type("video/mp4", ".mp4")
mimetypes.add_type("video/quicktime", ".mov")
mimetypes.add_type("video/x-matroska", ".mkv")
mimetypes.add_type("video/webm", ".webm")
mimetypes.add_type("audio/flac", ".flac")
mimetypes.add_type("audio/mp4", ".m4a")
mimetypes.add_type("audio/aac", ".aac")
mimetypes.add_type("audio/ogg", ".ogg")
mimetypes.add_type("audio/wav", ".wav")
mimetypes.add_type("font/ttf", ".ttf")
mimetypes.add_type("font/otf", ".otf")
mimetypes.add_type("font/collection", ".ttc")

# Lock for tkinter file dialogs (must run one at a time)
_dialog_lock = threading.Lock()


def _ext_pattern(exts: set[str]) -> str:
    return " ".join(f"*{e}" for e in sorted(exts))


def _open_file_dialog(kind: str) -> str:
    """Open a native Windows file picker dialog and return the chosen path."""
    with _dialog_lock:
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        try:
            if kind == "background":
                bg_exts = VIDEO_EXTENSIONS | IMAGE_EXTENSIONS
                filetypes = [
                    ("所有支持的背景 (视频/图片)", _ext_pattern(bg_exts)),
                    ("视频文件", _ext_pattern(VIDEO_EXTENSIONS)),
                    ("图片文件", _ext_pattern(IMAGE_EXTENSIONS)),
                    ("所有文件", "*.*"),
                ]
                title = "选择背景视频或图片"
            elif kind == "audio":
                filetypes = [
                    ("音频文件", _ext_pattern(AUDIO_EXTENSIONS)),
                    ("所有文件", "*.*"),
                ]
                title = "选择独立音频文件"
            elif kind == "lrc":
                filetypes = [
                    ("歌词文件 (*.lrc)", _ext_pattern(LYRIC_EXTENSIONS)),
                    ("所有文件", "*.*"),
                ]
                title = "导入 LRC 歌词文件"
            elif kind == "font":
                filetypes = [
                    ("字体文件 (*.ttf;*.otf;*.ttc)", _ext_pattern(FONT_EXTENSIONS)),
                    ("所有文件", "*.*"),
                ]
                title = "导入自定义字体文件"
            else:
                filetypes = [("所有文件", "*.*")]
                title = "选择文件"

            path = filedialog.askopenfilename(title=title, filetypes=filetypes)
            return path or ""
        finally:
            root.destroy()


def _save_file_dialog(default_ext: str = ".mp4", initial_name: str = "lyric_video.mp4") -> str:
    """Open a native Windows save-as dialog for output video."""
    with _dialog_lock:
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        try:
            ext = default_ext if default_ext.startswith(".") else f".{default_ext}"
            if ext == ".mov":
                filetypes = [
                    ("MOV 视频 (推荐用于 PCM 无损音频)", "*.mov"),
                    ("MKV 视频 (全能容器)", "*.mkv"),
                    ("MP4 视频 (推荐用于 AAC)", "*.mp4"),
                ]
            elif ext == ".mkv":
                filetypes = [
                    ("MKV 视频 (全能容器)", "*.mkv"),
                    ("MOV 视频 (推荐用于 PCM 无损音频)", "*.mov"),
                    ("MP4 视频 (推荐用于 AAC)", "*.mp4"),
                ]
            else:
                filetypes = [
                    ("MP4 视频 (通用高兼容)", "*.mp4"),
                    ("MOV 视频 (支持 PCM 无损音频)", "*.mov"),
                    ("MKV 视频 (全能容器)", "*.mkv"),
                ]

            path = filedialog.asksaveasfilename(
                title="选择导出视频保存位置",
                defaultextension=ext,
                initialfile=initial_name,
                filetypes=filetypes,
            )
            return path or ""
        finally:
            root.destroy()


class AppContext:
    """Shared application state injected into the HTTP request handler."""

    def __init__(self) -> None:
        self.font_manager = FontManager()
        self.render_manager = RenderManager()
        self.encoders = detect_available_encoders()
        self.allowed_media_paths: set[str] = set()
        self.server: ThreadingHTTPServer | None = None

    def allow_path(self, file_path: str) -> None:
        if file_path:
            try:
                self.allowed_media_paths.add(str(Path(file_path).resolve()))
            except OSError:
                pass

    def is_path_allowed(self, file_path: str) -> bool:
        try:
            resolved = str(Path(file_path).resolve())
            return resolved in self.allowed_media_paths
        except OSError:
            return False


def create_handler(ctx: AppContext):
    class RequestHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            # Suppress noisy per-request console logs
            pass

        def _send_json(self, data: Any, status: int = 200) -> None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _read_json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            return json.loads(raw.decode("utf-8"))

        def _serve_file(self, file_path: Path, allow_range: bool = False) -> None:
            if not file_path.exists() or not file_path.is_file():
                self.send_error(HTTPStatus.NOT_FOUND, "File not found")
                return

            file_size = file_path.stat().st_size
            ctype, _ = mimetypes.guess_type(str(file_path))
            ctype = ctype or "application/octet-stream"

            range_header = self.headers.get("Range") if allow_range else None
            start = 0
            end = file_size - 1
            status = HTTPStatus.OK

            if range_header and range_header.startswith("bytes="):
                try:
                    spec = range_header.replace("bytes=", "").split(",")[0].strip()
                    s_str, e_str = spec.split("-", 1)
                    if s_str:
                        start = int(s_str)
                    if e_str:
                        end = int(e_str)
                    if start >= file_size or start < 0:
                        self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                        self.send_header("Content-Range", f"bytes */{file_size}")
                        self.end_headers()
                        return
                    end = min(end, file_size - 1)
                    status = HTTPStatus.PARTIAL_CONTENT
                except ValueError:
                    start, end = 0, file_size - 1

            chunk_len = max(0, end - start + 1)
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(chunk_len))
            if status == HTTPStatus.PARTIAL_CONTENT:
                self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()

            try:
                with file_path.open("rb") as fh:
                    fh.seek(start)
                    remaining = chunk_len
                    buf_size = 64 * 1024
                    while remaining > 0:
                        data = fh.read(min(buf_size, remaining))
                        if not data:
                            break
                        self.wfile.write(data)
                        remaining -= len(data)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                # Browser aborted media seek request; completely normal
                pass

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)

            if path == "/" or path == "/index.html":
                self._serve_file(WEB_DIR / "index.html")
                return

            if path.startswith("/static/"):
                rel = path[len("/static/"):].lstrip("/")
                target = (WEB_DIR / rel).resolve()
                if WEB_DIR.resolve() not in target.parents and target != WEB_DIR.resolve():
                    self.send_error(HTTPStatus.FORBIDDEN)
                    return
                self._serve_file(target)
                return

            if path == "/api/system":
                self._send_json({
                    "app_name": APP_NAME,
                    "version": APP_VERSION,
                    "encoders": ctx.encoders,
                    "fonts": ctx.font_manager.list_fonts(),
                    "aspect_ratios": [
                        {"key": k, "w": v[0], "h": v[1], "label": v[2]}
                        for k, v in ASPECT_RATIOS.items()
                    ],
                    "resolution_tiers": [
                        {"key": k, **v} for k, v in RESOLUTION_TIERS.items()
                    ],
                    "allowed_fps": ALLOWED_FPS,
                    "allowed_sample_rates": ALLOWED_SAMPLE_RATES,
                    "allowed_audio_bitrates": ALLOWED_AUDIO_BITRATES,
                    "audio_codecs": [
                        {"key": k, **v} for k, v in AUDIO_CODECS.items()
                    ],
                    "video_quality_presets": [
                        {"key": k, **v} for k, v in VIDEO_QUALITY_PRESETS.items()
                    ],
                })
                return

            if path == "/api/media":
                raw_path = unquote(qs.get("path", [""])[0])
                if not raw_path or not ctx.is_path_allowed(raw_path):
                    self.send_error(HTTPStatus.FORBIDDEN, "Access denied")
                    return
                self._serve_file(Path(raw_path), allow_range=True)
                return

            if path == "/api/font":
                font_id = qs.get("id", [""])[0]
                info = ctx.font_manager.get_by_id(font_id)
                if not info:
                    self.send_error(HTTPStatus.NOT_FOUND, "Font not found")
                    return
                self._serve_file(Path(info["path"]))
                return

            if path == "/api/render/status":
                job_id = qs.get("job_id", [""])[0]
                job = ctx.render_manager.get_job(job_id)
                if not job:
                    self._send_json({"error": "未找到对应的渲染任务"}, status=404)
                    return
                self._send_json(job.to_dict())
                return

            self.send_error(HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path

            try:
                body = self._read_json_body()
            except Exception as exc:
                self._send_json({"error": f"无效的请求数据: {exc}"}, status=400)
                return

            try:
                if path == "/api/dialog/open":
                    kind = body.get("kind", "background")
                    selected = _open_file_dialog(kind)
                    if not selected:
                        self._send_json({"cancelled": True})
                        return

                    ctx.allow_path(selected)
                    if kind in ("background", "audio"):
                        info = probe_media(selected)
                        self._send_json({"cancelled": False, "media": info})
                        return
                    if kind == "lrc":
                        lrc_data = parse_lrc_file(selected)
                        self._send_json({"cancelled": False, "lrc": lrc_data})
                        return
                    if kind == "font":
                        font_entry = ctx.font_manager.register_custom_font(selected)
                        self._send_json({
                            "cancelled": False,
                            "font": font_entry,
                            "fonts": ctx.font_manager.list_fonts(),
                        })
                        return
                    self._send_json({"cancelled": False, "path": selected})
                    return

                if path == "/api/dialog/save":
                    default_ext = body.get("default_ext", ".mp4")
                    initial_name = body.get("initial_name", "lyric_video.mp4")
                    selected = _save_file_dialog(default_ext=default_ext, initial_name=initial_name)
                    self._send_json({"cancelled": not bool(selected), "path": selected})
                    return

                if path == "/api/probe":
                    file_path = body.get("path", "")
                    ctx.allow_path(file_path)
                    info = probe_media(file_path)
                    self._send_json({"media": info})
                    return

                if path == "/api/lrc/parse":
                    if body.get("text") is not None:
                        lrc_data = parse_lrc_text(body["text"])
                    else:
                        lrc_data = parse_lrc_file(body.get("path", ""))
                    self._send_json({"lrc": lrc_data})
                    return

                if path == "/api/render/start":
                    style_cfg = body.get("style") or {}
                    font_info = None
                    if style_cfg.get("font_id"):
                        font_info = ctx.font_manager.get_by_id(style_cfg["font_id"])
                    elif style_cfg.get("font_family"):
                        font_info = ctx.font_manager.get_by_family(style_cfg["font_family"])

                    job = ctx.render_manager.start_render(body, font_info=font_info)
                    self._send_json(job.to_dict())
                    return

                if path == "/api/render/cancel":
                    job_id = body.get("job_id", "")
                    ok = ctx.render_manager.cancel_job(job_id)
                    self._send_json({"ok": ok})
                    return

                if path == "/api/open-folder":
                    target = body.get("path", "")
                    if target and Path(target).exists():
                        subprocess.Popen(["explorer", "/select,", str(Path(target).resolve())])
                        self._send_json({"ok": True})
                    else:
                        self._send_json({"ok": False, "error": "文件不存在"}, status=404)
                    return

                if path == "/api/shutdown":
                    self._send_json({"ok": True})
                    if ctx.server:
                        threading.Thread(target=ctx.server.shutdown, daemon=True).start()
                    return

                self.send_error(HTTPStatus.NOT_FOUND)
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=500)

    return RequestHandler


def start_server(host: str = "127.0.0.1", port: int = 0) -> tuple[ThreadingHTTPServer, int, AppContext]:
    """Start the local ThreadingHTTPServer on an available port."""
    ctx = AppContext()
    handler_cls = create_handler(ctx)
    server = ThreadingHTTPServer((host, port), handler_cls)
    ctx.server = server
    actual_port = server.server_address[1]
    return server, actual_port, ctx
