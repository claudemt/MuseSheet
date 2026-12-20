from __future__ import annotations

import base64
from contextlib import contextmanager, suppress
from functools import lru_cache
import gzip
from hashlib import sha256
import json
import mimetypes
import os
from pathlib import Path
import secrets
from shutil import which
import socket
import subprocess
import tempfile
from threading import Thread
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit
from urllib.request import ProxyHandler, build_opener

from ..project import WEB
from ..storage import sha_file, write_json
from .pdf_quality import audit_pdf


def check_visible_staves(value, index):
    if value is None:
        return None
    if not isinstance(value, list) or not value or not all(isinstance(key, str) for key in value):
        raise ValueError("请至少选择一个可打印的谱表。")
    available = [f"{part}:{staff}" for part, item in enumerate(index["parts"])
                 for staff in range(1, item["staves"] + 1)]
    selected = set(value)
    if len(selected) != len(value) or not selected <= set(available):
        raise ValueError("打印选择包含当前谱中不存在的谱表。")
    return [key for key in available if key in selected] if len(selected) < len(available) else None


@contextmanager
def _print_server(xml, input_payload):
    from .core import render_window
    from .passages import span_index

    secret = secrets.token_urlsafe(32)
    entry = "/" + secret + "/"
    staff_sizes = [len(part["measures"]) for part in input_payload["index"]["parts"]]
    bar_count = max(staff_sizes, default=0)
    payload = _json_bytes(input_payload)

    @lru_cache(maxsize=1)
    def all_spans():
        return span_index(xml, 0, bar_count)["spans"]

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            address = f"127.0.0.1:{self.server.server_port}"
            path = unquote(urlsplit(self.path).path)
            if self.headers.get("Host") != address or not path.startswith(entry):
                self.send_error(404)
                return
            if self.headers.get("Sec-Fetch-Site") == "cross-site":
                self.send_error(403)
                return
            parts = path[len(entry):].split("/")
            try:
                if parts == ["input.json"]:
                    data, media_type = payload, "application/json; charset=utf-8"
                elif len(parts) == 3 and parts[0] in ("projection", "spans"):
                    route, offset, count = parts
                    offset, count = int(offset), int(count)
                    if not 0 <= offset < bar_count or not 1 <= count <= 96:
                        raise ValueError("打印曲谱范围有误。")
                    if route == "projection":
                        data = render_window(xml, offset, count)
                        media_type = "application/xml"
                    else:
                        data = _json_bytes({"spans": [
                            span for span in all_spans()
                            if span["start"]["bar"] < offset + count and span["end"]["bar"] >= offset
                        ]})
                        media_type = "application/json; charset=utf-8"
                else:
                    if any(not part or part.startswith(".") or any(c in part for c in "\\:\0")
                           for part in parts):
                        self.send_error(404)
                        return
                    file = WEB.joinpath(*parts).resolve()
                    if not file.is_relative_to(WEB) or not file.is_file():
                        self.send_error(404)
                        return
                    data = file.read_bytes()
                    media_type = ("text/javascript" if file.suffix == ".js" else
                                  mimetypes.guess_type(file)[0] or "application/octet-stream")
            except (OSError, ValueError) as exc:
                self.send_error(400, explain=str(exc))
                return
            self.send_response(200)
            self.send_header("Content-Type", media_type)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                             "img-src 'self' data: blob:; object-src 'none'; "
                             "base-uri 'none'; frame-ancestors 'none'")
            if len(data) > 4096 and "gzip" in self.headers.get("Accept-Encoding", ""):
                try:
                    data = gzip.compress(data, compresslevel=1, mtime=0)
                except MemoryError:
                    pass
                else:
                    self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            with suppress(BrokenPipeError, ConnectionResetError):
                self.wfile.write(data)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}{entry}print.html"
        finally:
            server.shutdown()
            thread.join()


def _json_bytes(payload):
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _find_browser():
    override = os.environ.get("MUSESHEET_PRINT_BROWSER")
    if override:
        browser = Path(override).expanduser()
        if not browser.is_file():
            raise ValueError("配置的 PDF 打印浏览器不存在。")
        return str(browser)
    windows_dirs = [Path(os.environ[key]) for key in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")
                    if key in os.environ]
    for relative in ("Microsoft/Edge/Application/msedge.exe", "Google/Chrome/Application/chrome.exe"):
        for directory in windows_dirs:
            browser = directory / relative
            if browser.is_file():
                return str(browser)
    for name in ("msedge", "microsoft-edge", "chrome", "google-chrome", "chromium", "chromium-browser"):
        if browser := which(name):
            return browser
    raise ValueError("PDF 打印需要安装 Microsoft Edge 或 Google Chrome。")


@contextmanager
def _browser_tab(browser, profile):
    from websockets.sync.client import connect

    flags = dict(creationflags=subprocess.CREATE_NO_WINDOW) if os.name == "nt" else {}
    command = [browser, "--headless=new", "--no-first-run", "--disable-background-networking",
               "--disable-extensions", "--disable-sync", "--no-proxy-server",
               "--remote-debugging-port=0", f"--user-data-dir={profile}", "about:blank"]
    with subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **flags) as process:
        debug_port = profile / "DevToolsActivePort"
        opener = build_opener(ProxyHandler({}))
        deadline = time.monotonic() + 60
        endpoint = None
        try:
            while time.monotonic() < deadline and process.poll() is None:
                if debug_port.is_file():
                    try:
                        port = int(debug_port.read_text(encoding="utf-8").splitlines()[0])
                        with opener.open(f"http://127.0.0.1:{port}/json/list", timeout=2) as response:
                            tabs = json.load(response)
                        endpoint = next(target["webSocketDebuggerUrl"] for target in tabs if target["type"] == "page")
                        break
                    except (OSError, ValueError, KeyError, StopIteration, IndexError):
                        pass
                time.sleep(0.15)
            if endpoint is None:
                raise RuntimeError("无法启动用于 A4 打印的本地浏览器。")
            address = urlsplit(endpoint)
            if address.scheme != "ws" or address.hostname != "127.0.0.1" or address.port != port:
                raise RuntimeError("浏览器返回的调试地址不是本地打印进程。")
            with socket.create_connection((address.hostname, port), timeout=5) as transport:
                transport.settimeout(None)
                with connect(endpoint, sock=transport, max_size=None, open_timeout=5, close_timeout=1) as connection:
                    yield connection
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


class _Page:
    def __init__(self, connection):
        self.connection = connection
        self.seq = 0

    def call(self, method, *, timeout=60, **params):
        self.seq += 1
        self.connection.send(json.dumps({"id": self.seq, "method": method, "params": params}))
        deadline = time.monotonic() + timeout
        try:
            while (remaining := deadline - time.monotonic()) > 0:
                reply = json.loads(self.connection.recv(timeout=remaining))
                if reply.get("id") != self.seq:
                    continue
                if "error" in reply:
                    raise RuntimeError(reply["error"]["message"])
                return reply["result"]
        except TimeoutError:
            pass
        raise TimeoutError(f"浏览器打印等待超时（{method}）。")

    def ready(self):
        deadline = time.monotonic() + 900
        while time.monotonic() < deadline:
            result = self.call("Runtime.evaluate", expression=(
                "({status: document.body?.dataset.printStatus, error: document.body?.dataset.printError, "
                "pages: Number(document.body?.dataset.printPages) || 0})"
            ), returnByValue=True)["result"].get("value") or {}
            if result.get("status") == "ready":
                pages = result.get("pages", 0)
                if not isinstance(pages, int) or pages < 1:
                    raise ValueError("浏览器排版没有生成可打印的 A4 谱页。")
                return pages
            if result.get("status") == "error":
                raise ValueError(result.get("error") or "浏览器谱面排版失败。")
            time.sleep(0.2)
        raise TimeoutError("浏览器未完成 A4 排版，未写入 PDF。")

    def print(self, output):
        job = self.call("Page.printToPDF", timeout=600, preferCSSPageSize=True, printBackground=True,
                        displayHeaderFooter=False, marginTop=0, marginBottom=0, marginLeft=0, marginRight=0,
                        paperWidth=210 / 25.4, paperHeight=297 / 25.4, transferMode="ReturnAsStream")
        stream = job["stream"]
        try:
            with output.open("wb") as handle:
                while True:
                    chunk = self.call("IO.read", handle=stream, size=1024 * 1024)
                    data = chunk["data"]
                    handle.write(base64.b64decode(data) if chunk.get("base64Encoded") else data.encode())
                    if chunk.get("eof"):
                        break
        finally:
            self.call("IO.close", handle=stream)

    def engraving_findings(self):
        return self.call("Runtime.evaluate", expression="globalThis.printEngravingFindings || []",
                         returnByValue=True)["result"].get("value", [])

    def cursor_systems(self):
        return self.call("Runtime.evaluate", expression="globalThis.printCursorSystems",
                         returnByValue=True)["result"].get("value", [])


def render_a4_pdf(source, output, proof, visible_staves=None, *, cursor=False, hide_empty_staves=None):
    from .core import inspect

    import pymupdf

    source, output, proof = map(Path, (source, output, proof))
    xml = source.read_bytes()
    revision = sha256(xml).hexdigest()
    index = inspect(xml)
    selected = check_visible_staves(visible_staves, index)
    title = index["header"].get("title") or source.stem
    browser = _find_browser()
    with tempfile.TemporaryDirectory(dir=output.parent, prefix="print-profile-", ignore_cleanup_errors=True) as temp:
        payload = {"index": index, "title": title, "visibleStaves": selected, "cursor": cursor,
                   "hideEmptyStaves": bool(hide_empty_staves)}
        with _print_server(xml, payload) as url, _browser_tab(browser, Path(temp)) as connection:
            page = _Page(connection)
            nav = page.call("Page.navigate", url=url)
            if nav.get("errorText"):
                raise RuntimeError(f"无法打开本地打印页面：{nav['errorText']}")
            page_count = page.ready()
            findings = page.engraving_findings()
            systems = page.cursor_systems() if cursor else None
            page.print(output)
    points_per_mm = 72 / 25.4
    cleaned = output.with_name(output.stem + ".clean.pdf")
    with pymupdf.open(output) as pdf:
        if pdf.page_count != page_count:
            raise ValueError("打印输出的页数与 A4 谱面不一致。")
        for page in pdf:
            if (abs(page.rect.width - 210 * points_per_mm) > 1.0
                    or abs(page.rect.height - 297 * points_per_mm) > 1.0):
                raise ValueError("打印输出的页面尺寸不是 A4。")
        pages = pdf.page_count
        pdf.set_metadata({"title": title, "author": "", "subject": "", "keywords": "",
                          "creator": "", "producer": ""})
        if hasattr(pdf, "del_xml_metadata"):
            pdf.del_xml_metadata()
        pdf.save(cleaned, garbage=3, deflate=True)
    cleaned.replace(output)
    validation = audit_pdf(output, expected_title=title, engraving_findings=findings, expected_pages=pages)
    if not validation["ok"]:
        detail = "；".join(validation["errors"][:8])
        if findings:
            detail += "；findings=" + json.dumps(findings[:3], ensure_ascii=False)
        raise ValueError("PDF 出版级校验未通过：" + detail)
    write_json(proof, {"renderer": "editor-a4", "pages": pages, "source_sha256": revision,
                       "pdf_sha256": sha_file(output), "visibleStaves": selected,
                       "engraving_findings": findings, "validation": validation})
    print(f"按编辑器 A4 版式打印完成，共 {pages} 页。")
    return systems
