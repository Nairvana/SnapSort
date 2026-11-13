from __future__ import annotations

import html
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

from fastapi import FastAPI, File, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from common.format import format_size, format_time
from server.network import is_private_client
from server.pairing import SESSION_COOKIE, PairingTokens, Sessions
from server.uploads import SavedFile, UploadRejected, save_upload

log = logging.getLogger(__name__)

MAX_FILES_PER_REQUEST = 50

_CSP = (
    "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
    "connect-src 'self'; img-src 'self' data:; form-action 'self'; base-uri 'none'"
)


@dataclass(frozen=True)
class TransferContext:
    workspace_id: int
    workspace_name: str
    receive_dir: Path
    max_bytes: int
    tokens: PairingTokens
    sessions: Sessions
    on_saved: Callable[[list[SavedFile], str], None]
    recent: Callable[[int], list[dict[str, str]]]


_UNAUTHORIZED = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>SnapSort</title></head>
<body style="font-family:sans-serif;padding:32px;line-height:1.7">
<h1 style="font-size:18px">需要配对</h1>
<p>请扫描电脑端「手机传输」页上的二维码重新配对；配对链接已失效或尚未使用过。</p>
</body></html>"""

_FORBIDDEN = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>SnapSort</title></head>
<body style="font-family:sans-serif;padding:32px;line-height:1.7">
<h1 style="font-size:18px">配对失败</h1>
<p>二维码已过期或已被使用，请在电脑上刷新配对链接后重新扫码。</p>
</body></html>"""

_PAGE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>SnapSort 手机传输</title>
<style>
  :root { color-scheme: light; }
  * { box-sizing: border-box; }
  body { margin: 0; background: #f4f5f7; color: #1f2328;
         font-family: -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif; }
  main { max-width: 520px; margin: 0 auto; padding: 24px 18px 48px; }
  h1 { font-size: 20px; margin: 0 0 4px; }
  h2 { font-size: 15px; margin: 0 0 10px; }
  .muted { color: #73797f; font-size: 13px; }
  .card { background: #fff; border-radius: 14px; padding: 18px; margin-top: 16px;
          box-shadow: 0 1px 3px rgba(0, 0, 0, .08); }
  .pick { display: block; padding: 14px; border: 1.5px dashed #c4c8ce; border-radius: 10px;
          text-align: center; color: #3b6fd4; font-size: 15px; cursor: pointer; }
  .pick input { display: none; }
  #send { display: block; width: 100%; margin-top: 12px; padding: 14px; border: 0;
          border-radius: 10px; background: #3b6fd4; color: #fff; font-size: 16px; }
  #send:disabled { background: #b8c4d8; }
  #track { height: 6px; margin-top: 12px; border-radius: 3px; background: #eceef1; overflow: hidden; }
  #fill { display: block; height: 100%; width: 0; background: #3b6fd4; transition: width .15s; }
  ul { list-style: none; margin: 0; padding: 0; }
  li { display: flex; justify-content: space-between; gap: 12px; padding: 9px 0;
       border-bottom: 1px solid #f0f1f3; font-size: 14px; }
  li:last-child { border-bottom: 0; }
  li span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  li em { color: #73797f; font-style: normal; font-size: 12px; white-space: nowrap; }
</style>
</head>
<body>
<main>
  <h1>SnapSort 手机传输</h1>
  <p class="muted">工作区：__WORKSPACE__　·　单文件上限 __MAX_MB__ MB</p>
  <div class="card">
    <label class="pick">选择文件<input id="files" type="file" multiple></label>
    <button id="send" disabled>发送到电脑</button>
    <div id="track"><i id="fill"></i></div>
    <p id="status" class="muted"></p>
  </div>
  <div class="card">
    <h2>最近上传</h2>
    <ul id="recent"><li class="muted">读取中…</li></ul>
  </div>
</main>
<script>
const input = document.getElementById('files');
const send = document.getElementById('send');
const fill = document.getElementById('fill');
const status = document.getElementById('status');

input.addEventListener('change', () => {
  send.disabled = input.files.length === 0;
  status.textContent = input.files.length ? '已选择 ' + input.files.length + ' 个文件' : '';
});

send.addEventListener('click', () => {
  if (!input.files.length) return;
  const body = new FormData();
  for (const file of input.files) body.append('files', file, file.name);
  const xhr = new XMLHttpRequest();
  xhr.open('POST', '/api/upload');
  xhr.upload.onprogress = event => {
    if (event.lengthComputable) fill.style.width = (event.loaded / event.total * 100).toFixed(1) + '%';
  };
  xhr.onload = () => {
    fill.style.width = '0%';
    let payload = null;
    try { payload = JSON.parse(xhr.responseText); } catch (error) { payload = null; }
    if (!payload) { status.textContent = '上传失败（HTTP ' + xhr.status + '）'; send.disabled = false; return; }
    const saved = payload.saved || [];
    const failed = payload.failed || [];
    let text = '成功 ' + saved.length + ' 个，失败 ' + failed.length + ' 个';
    if (failed.length) text += '：' + failed.map(item => item.name + '（' + item.error + '）').join('；');
    status.textContent = text;
    input.value = '';
    send.disabled = true;
    loadRecent();
  };
  xhr.onerror = () => {
    fill.style.width = '0%';
    status.textContent = '网络错误，请确认手机和电脑在同一局域网。';
    send.disabled = false;
  };
  send.disabled = true;
  xhr.send(body);
});

async function loadRecent() {
  try {
    const response = await fetch('/api/recent?limit=8', { cache: 'no-store' });
    if (!response.ok) return;
    const data = await response.json();
    const list = document.getElementById('recent');
    list.textContent = '';
    if (!data.items.length) {
      const empty = document.createElement('li');
      empty.className = 'muted';
      empty.textContent = '还没有上传记录。';
      list.appendChild(empty);
      return;
    }
    for (const item of data.items) {
      const row = document.createElement('li');
      const name = document.createElement('span');
      name.textContent = item.file_name;
      const meta = document.createElement('em');
      meta.textContent = item.size_label + ' · ' + item.time_label;
      row.append(name, meta);
      list.appendChild(row);
    }
  } catch (error) { /* 离线时静默，上传结果已单独展示 */ }
}

loadRecent();
</script>
</body>
</html>"""


def render_page(workspace_name: str, max_bytes: int) -> str:
    return (
        _PAGE.replace("__WORKSPACE__", html.escape(workspace_name, quote=True))
        .replace("__MAX_MB__", str(max(1, max_bytes // (1024 * 1024))))
    )


def _session_valid(request: Request, ctx: TransferContext) -> bool:
    return ctx.sessions.valid(request.cookies.get(SESSION_COOKIE, ""))


def _same_origin(request: Request) -> bool:
    origin = request.headers.get("origin")
    if not origin:
        return True
    return urlsplit(origin).netloc.lower() == request.headers.get("host", "").lower()


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else ""


def create_app(ctx: TransferContext) -> FastAPI:
    app = FastAPI(title="SnapSort 手机传输", docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def secure(request: Request, call_next):
        if not is_private_client(_client_ip(request)):
            return JSONResponse({"error": "仅允许局域网访问"}, status_code=403)
        response: Response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = _CSP
        return response

    @app.get("/health")
    def health() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/pair")
    def pair(t: str = "") -> Response:
        if not ctx.tokens.consume(t):
            return HTMLResponse(_FORBIDDEN, status_code=403)
        session_id = ctx.sessions.create()
        response = RedirectResponse("/", status_code=303)
        response.set_cookie(
            SESSION_COOKIE,
            session_id,
            max_age=ctx.sessions.ttl_seconds,
            httponly=True,
            samesite="strict",
            path="/",
        )
        return response

    @app.get("/")
    def index(request: Request) -> Response:
        if not _session_valid(request, ctx):
            return HTMLResponse(_UNAUTHORIZED, status_code=401)
        return HTMLResponse(render_page(ctx.workspace_name, ctx.max_bytes))

    @app.post("/api/upload")
    def upload(
        request: Request, files: list[UploadFile] = File(...)
    ) -> JSONResponse:
        if not _session_valid(request, ctx):
            return JSONResponse({"error": "需要配对"}, status_code=401)
        if not _same_origin(request):
            return JSONResponse({"error": "跨站请求被拒绝"}, status_code=403)
        if len(files) > MAX_FILES_PER_REQUEST:
            return JSONResponse(
                {"error": f"一次最多上传 {MAX_FILES_PER_REQUEST} 个文件"}, status_code=400
            )

        saved: list[SavedFile] = []
        failed: list[dict[str, str]] = []
        for item in files:
            raw_name = item.filename or ""
            try:
                saved.append(
                    save_upload(
                        item.file,
                        filename=raw_name,
                        directory=ctx.receive_dir,
                        max_bytes=ctx.max_bytes,
                    )
                )
            except UploadRejected as exc:
                failed.append({"name": raw_name, "error": str(exc)})
            except OSError as exc:
                log.warning("上传保存失败(%s): %s", raw_name, exc)
                failed.append({"name": raw_name, "error": f"写入失败：{exc.strerror or exc}"})
            finally:
                item.file.close()

        if saved:
            try:
                ctx.on_saved(saved, _client_ip(request))
            except Exception:
                log.exception("上传记录写入失败")

        return JSONResponse(
            {
                "saved": [
                    {"name": item.name, "size": item.size, "sha256": item.sha256}
                    for item in saved
                ],
                "failed": failed,
            }
        )

    @app.get("/api/recent")
    def recent(request: Request, limit: int = 8) -> JSONResponse:
        if not _session_valid(request, ctx):
            return JSONResponse({"error": "需要配对"}, status_code=401)
        rows = ctx.recent(max(1, min(limit, 50)))
        return JSONResponse(
            {
                "items": [
                    {
                        "file_name": row["file_name"],
                        "size_label": format_size(row["size"]),
                        "time_label": format_time(row["created_at"]),
                        "status": row["status"],
                    }
                    for row in rows
                ]
            }
        )

    return app
