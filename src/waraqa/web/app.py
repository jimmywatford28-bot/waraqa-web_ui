"""HTTP interface of the local web app (Starlette)."""

from __future__ import annotations

import argparse
import contextlib
import ipaddress
import json
import logging
import multiprocessing
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import zipfile
from collections.abc import Sequence
from pathlib import Path

from starlette.applications import Starlette
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from .. import __version__
from ..book.export import DEFAULT_PAGE_SEPARATOR
from . import engine
from .jobs import (
    MAX_WORKERS,
    SUFFIXES,
    VERSIONS,
    BadRequest,
    JobStore,
    ModelOptions,
    Settings,
    model_files,
    output_name,
    safe_title,
)
from .projects import Busy, Projects

STATIC = Path(__file__).parent / "static"
PAGE_ID = re.compile(r"p\d{4,}")
SAFE_LEAF = re.compile(r"[^/\\\x00]+")
# Documents made from uploads are shown without scripts, forms or outside requests.
DOCUMENT_CSP = "sandbox; default-src 'none'; img-src 'self'; style-src 'unsafe-inline'"
APP_CSP = "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; object-src 'none'"


class LocalOnly:
    """Refuse changes sent by other websites open in the same browser, and add response headers."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = dict(scope["headers"])
        if scope["method"] not in ("GET", "HEAD") and headers.get(b"sec-fetch-site") in (b"cross-site", b"same-site"):
            await JSONResponse({"detail": "cross-site request refused"}, 403)(scope, receive, send)
            return

        async def with_headers(message) -> None:
            if message["type"] == "http.response.start":
                present = {k.lower() for k, _ in message["headers"]}
                message["headers"].append((b"x-content-type-options", b"nosniff"))
                if b"content-security-policy" not in present:
                    message["headers"].append((b"content-security-policy", APP_CSP.encode()))
                if b"cache-control" not in present:
                    message["headers"].append((b"cache-control", b"no-cache"))
            await send(message)

        await self.app(scope, receive, with_headers)


def _store(request: Request) -> JobStore:
    return request.app.state.store


def _doc_dir(request: Request) -> Path:
    return _store(request).doc_dir(request.path_params["job"], request.path_params["doc"])


async def index(_request: Request) -> Response:
    return FileResponse(STATIC / "index.html")


def config(request: Request) -> Response:
    options = _store(request).options
    return JSONResponse(
        {
            "waraqa": __version__,
            "versions": VERSIONS,
            "custom_reader": options.model is not None,
            "max_workers": MAX_WORKERS,
            "suffixes": sorted(SUFFIXES),
            "page_separator": DEFAULT_PAGE_SEPARATOR,
            "data_dir": str(_store(request).root.parent),
            "folders": _store(request).folders,
            "folders_editable": request.app.state.folders_editable,
        }
    )


def _folder_of(path: str | None) -> str:
    return str(Path(path).parent) if path else ""


def models(request: Request) -> Response:
    q = request.query_params
    settings = Settings.parse(
        {
            "mode": q.get("mode", "book"),
            "version": q.get("version", VERSIONS[0]),
            "english": q.get("english") != "false",
        }
    )
    files = model_files(settings, _store(request).options)
    return JSONResponse(
        {"ready": all(files.values()), "files": [{"name": name, "ready": bool(path)} for name, path in files.items()]}
    )


def _check_local(request: Request) -> None:
    if not request.app.state.folders_editable:
        raise HTTPException(403, "folders can only be chosen when the app listens on this computer only")


async def set_folders(request: Request) -> Response:
    _check_local(request)
    await run_in_threadpool(_store(request).set_folders, await _json(request))
    return JSONResponse(_store(request).folders)


async def _json(request: Request) -> object:
    try:
        return await request.json()
    except ValueError as exc:
        raise BadRequest("the request is not valid JSON") from exc


def list_jobs(request: Request) -> Response:
    return JSONResponse(_store(request).list())


async def create_job(request: Request) -> Response:
    async with request.form() as form:
        uploads = [f for f in form.getlist("files") if isinstance(f, UploadFile)]
        raw = form.get("settings_json", "{}")
        try:
            settings = Settings.parse(json.loads(raw if isinstance(raw, str) else ""))
        except json.JSONDecodeError as exc:
            raise BadRequest("settings_json is not valid JSON") from exc

        def saver(upload: UploadFile):
            def save(path: Path) -> None:
                with path.open("wb") as out:
                    shutil.copyfileobj(upload.file, out, 1 << 20)

            return save

        files = [(u.filename or "", saver(u)) for u in uploads]
        return JSONResponse(await run_in_threadpool(_store(request).create, files, settings), 201)


def get_job(request: Request) -> Response:
    return JSONResponse(_store(request).snapshot(request.path_params["job"]))


def stop_job(request: Request) -> Response:
    return JSONResponse(_store(request).stop(request.path_params["job"]))


def resume_job(request: Request) -> Response:
    return JSONResponse(_store(request).resume(request.path_params["job"]))


async def export_job(request: Request) -> Response:
    settings = await _json(request)
    return JSONResponse(await run_in_threadpool(_store(request).export, request.path_params["job"], settings))


def delete_job(request: Request) -> Response:
    _store(request).delete(request.path_params["job"])
    return Response(status_code=204)


def page(request: Request) -> Response:
    """A finished page as its record (.json), picture (.jpg), formatted text (.html) or Markdown (.md)."""
    page_id, kind = request.path_params["page"], request.path_params["kind"]
    if not PAGE_ID.fullmatch(page_id):
        raise HTTPException(404)
    folder = _doc_dir(request)
    if kind == "jpg":
        return _file(folder / "work" / "previews", f"{page_id}.jpg")
    path = _store(request).page_record(request.path_params["job"], request.path_params["doc"], page_id)
    if not path.is_file():
        raise HTTPException(404)
    record = json.loads(path.read_text(encoding="utf-8"))
    if "lines" not in record:  # line mode
        if kind == "json":
            return JSONResponse(record)
        raise HTTPException(404)
    job, doc = request.path_params["job"], request.path_params["doc"]
    roles = _store(request).roles(job, doc).get(page_id, {})
    item = engine.set_roles(engine.Page.from_dict(record), roles)
    if kind == "json":
        detected = {i: record["lines"][i]["role"] for i in roles}
        return JSONResponse(item.to_dict() | {"detected": detected, "fixed": sorted(engine.fixed_lines(item))})
    item = engine.leave_out(item, _store(request).excluded_roles(job))
    if kind == "html":
        return HTMLResponse(engine.page_html(item), headers={"content-security-policy": DOCUMENT_CSP})
    if kind == "md":
        return PlainTextResponse(engine.page_markdown(item))
    raise HTTPException(404)


async def set_roles(request: Request) -> Response:
    params = request.path_params
    roles = await _json(request)
    await run_in_threadpool(_store(request).set_roles, params["job"], params["doc"], params["page"], roles)
    return Response(status_code=204)


async def review_job(request: Request) -> Response:
    raw = await _json(request)
    return JSONResponse(await run_in_threadpool(_store(request).set_reviewed, request.path_params["job"], raw))


def _projects(request: Request) -> Projects:
    return request.app.state.projects


async def _on_project(request: Request, action: str) -> Response:
    _check_local(request)
    project, raw = request.path_params["project"], [await _json(request)] if action == "find_originals" else []
    return JSONResponse(await run_in_threadpool(getattr(_projects(request), action), project, *raw))


async def open_project(request: Request) -> Response:
    _check_local(request)
    return JSONResponse(await run_in_threadpool(_projects(request).open, await _json(request)))


async def project_originals(request: Request) -> Response:
    return await _on_project(request, "find_originals")


async def project_portable(request: Request) -> Response:
    return await _on_project(request, "make_portable")


async def project_copies(request: Request) -> Response:
    return await _on_project(request, "copy_pdfs")


def list_projects(request: Request) -> Response:
    return JSONResponse(_projects(request).list())


async def scan_folder(request: Request) -> Response:
    _check_local(request)
    return JSONResponse(await run_in_threadpool(_projects(request).scan, await _json(request)))


async def create_project(request: Request) -> Response:
    _check_local(request)
    return JSONResponse(await run_in_threadpool(_projects(request).create, await _json(request)), 201)


def get_project(request: Request) -> Response:
    return JSONResponse(_projects(request).snapshot(request.path_params["project"]))


def stop_project(request: Request) -> Response:
    return JSONResponse(_projects(request).stop(request.path_params["project"]))


def resume_project(request: Request) -> Response:
    return JSONResponse(_projects(request).resume(request.path_params["project"]))


async def export_project(request: Request) -> Response:
    raw = await _json(request)
    return JSONResponse(await run_in_threadpool(_projects(request).export, request.path_params["project"], raw))


def delete_project(request: Request) -> Response:
    _projects(request).delete(request.path_params["project"])
    return Response(status_code=204)


def _file(folder: Path, name: str) -> Response:
    path = folder / name
    if not SAFE_LEAF.fullmatch(name) or name in (".", "..") or not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, headers={"content-security-policy": DOCUMENT_CSP})


def page_asset(request: Request) -> Response:
    return _file(_doc_dir(request) / "work" / "assets", request.path_params["name"])


def output_asset(request: Request) -> Response:
    return _file(_doc_dir(request) / "out" / "assets", request.path_params["name"])


def output(request: Request) -> Response:
    name = request.path_params["name"]
    if not SAFE_LEAF.fullmatch(name) or name in (".", ".."):
        raise HTTPException(404)
    path = _store(request).output_file(request.path_params["job"], request.path_params["doc"], name)
    response = _file(path.parent, path.name)
    if "download" in request.query_params:
        title = _store(request).snapshot(request.path_params["job"])["docs"][request.path_params["doc"]]["name"]
        nice = FileResponse(path, filename=output_name(title, name))
        response.headers["content-disposition"] = nice.headers["content-disposition"]
    elif Path(name).suffix in (".md", ".txt", ".jsonl"):
        response.headers["content-type"] = "text/plain; charset=utf-8"
    return response


def archive(request: Request) -> Response:
    store, job_id = _store(request), request.path_params["job"]
    job = store.snapshot(job_id)
    if not any(d["files"] for d in job["docs"]):
        raise HTTPException(404, "no results yet")
    with tempfile.NamedTemporaryFile(prefix="waraqa-", suffix=".zip", delete=False) as handle:
        path = Path(handle.name)
    try:
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
            for k, doc in enumerate(job["docs"]):
                out = store.doc_dir(job_id, k) / "out"
                folder = f"{k + 1:02d}-{safe_title(doc['name'])}"
                pdf = store.output_file(job_id, k, "searchable.pdf")
                if pdf.is_file() and pdf.parent != out:
                    zf.write(pdf, f"{folder}/searchable.pdf")
                for file in sorted(out.rglob("*")):
                    if file.is_file():
                        zf.write(file, f"{folder}/{file.relative_to(out).as_posix()}")
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return FileResponse(path, filename="waraqa-results.zip", background=BackgroundTask(path.unlink, missing_ok=True))


def _bad_request(_request: Request, exc: Exception) -> Response:
    return JSONResponse({"detail": str(exc)}, 400)


def _busy(_request: Request, exc: Exception) -> Response:
    assert isinstance(exc, Busy)
    return JSONResponse({"detail": str(exc), "host": exc.host}, 409)


def _disk_error(_request: Request, exc: Exception) -> Response:
    logging.getLogger(__name__).error("a file could not be read or saved", exc_info=exc)
    reason = getattr(exc, "strerror", None) or type(exc).__name__
    return JSONResponse({"detail": f"A file could not be read or saved ({reason}). Is its drive connected?"}, 500)


def _not_found(_request: Request, _exc: Exception) -> Response:
    return JSONResponse({"detail": "not found"}, 404)


def _http_error(_request: Request, exc: Exception) -> Response:
    assert isinstance(exc, HTTPException)
    return JSONResponse({"detail": exc.detail}, exc.status_code)


def create_app(
    store: JobStore, allowed_hosts: Sequence[str] = ("127.0.0.1", "localhost"), *, folders_editable: bool = True
) -> Starlette:
    projects = Projects(store)

    @contextlib.asynccontextmanager
    async def lifespan(_app: Starlette):
        store.start()
        projects.start()
        yield
        await run_in_threadpool(store.close)
        await run_in_threadpool(projects.close)

    job = "/api/jobs/{job}"
    doc = job + "/docs/{doc:int}"
    project = "/api/projects/{project}"
    app = Starlette(
        routes=[
            Route("/", index),
            Route("/api/config", config),
            Route("/api/models", models),
            Route("/api/folders", set_folders, methods=["PUT"]),
            Route("/api/projects", list_projects, methods=["GET"]),
            Route("/api/projects", create_project, methods=["POST"]),
            Route("/api/projects/scan", scan_folder, methods=["POST"]),
            Route("/api/projects/open", open_project, methods=["POST"]),
            Route(project, get_project, methods=["GET"]),
            Route(project + "/originals", project_originals, methods=["POST"]),
            Route(project + "/portable", project_portable, methods=["POST"]),
            Route(project + "/copies", project_copies, methods=["POST"]),
            Route(project, delete_project, methods=["DELETE"]),
            Route(project + "/stop", stop_project, methods=["POST"]),
            Route(project + "/resume", resume_project, methods=["POST"]),
            Route(project + "/export", export_project, methods=["POST"]),
            Route("/api/jobs", list_jobs, methods=["GET"]),
            Route("/api/jobs", create_job, methods=["POST"]),
            Route(job, get_job, methods=["GET"]),
            Route(job, delete_job, methods=["DELETE"]),
            Route(job, review_job, methods=["PATCH"]),
            Route(job + "/stop", stop_job, methods=["POST"]),
            Route(job + "/resume", resume_job, methods=["POST"]),
            Route(job + "/export", export_job, methods=["POST"]),
            Route(job + "/results.zip", archive),
            Route(doc + "/pages/assets/{name}", page_asset),
            Route(doc + "/pages/{page}.{kind}", page),
            Route(doc + "/pages/{page}/roles", set_roles, methods=["PATCH"]),
            Route(doc + "/files/assets/{name}", output_asset),
            Route(doc + "/files/{name}", output),
            Mount("/static", StaticFiles(directory=STATIC)),
        ],
        middleware=[Middleware(TrustedHostMiddleware, allowed_hosts=list(allowed_hosts)), Middleware(LocalOnly)],
        exception_handlers={
            BadRequest: _bad_request,
            Busy: _busy,
            KeyError: _not_found,
            OSError: _disk_error,
            HTTPException: _http_error,
        },
        lifespan=lifespan,
    )
    app.state.store = store
    app.state.projects = projects
    app.state.folders_editable = folders_editable
    return app


def _is_loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host == "localhost"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="waraqa web", description="Local web interface for Waraqa.")
    parser.add_argument("--host", default="127.0.0.1", help="address to listen on (default: this computer only)")
    parser.add_argument("--port", type=int, default=7860)
    parser.add_argument("--data", type=Path, default=Path("~/.waraqa/web"), help="folder for uploads and results")
    parser.add_argument("--open", action="store_true", help="open the page in the default browser")
    parser.add_argument("--allowed-host", action="append", help="host name accepted in requests (repeatable)")
    parser.add_argument("--model", type=Path, help="path to a local reader .onnx model")
    parser.add_argument("--layout-model", type=Path, help="path to a local turath layout .onnx model")
    parser.add_argument("--model-dir", type=Path, help="directory containing local models/ and book/ ONNX files")
    parser.add_argument("--output-dir", type=Path, help="also copy finished exports to this folder")
    parser.add_argument("--exit-with-parent", action="store_true", help=argparse.SUPPRESS)  # desktop app
    args = parser.parse_args(argv)

    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    loopback = _is_loopback(args.host)
    if not loopback:
        logging.warning("listening on %s: anyone who can reach this address can use the app (no login)", args.host)
    hosts = args.allowed_host or (["127.0.0.1", "localhost", args.host] if loopback else ["*"])
    store = JobStore(args.data, ModelOptions(args.model_dir, args.model, args.layout_model), args.output_dir)
    if args.open:
        import webbrowser

        shown = args.host if loopback else "127.0.0.1"
        threading.Timer(1.0, webbrowser.open, [f"http://{shown}:{args.port}"]).start()
    app = create_app(store, hosts, folders_editable=loopback)
    server = uvicorn.Server(uvicorn.Config(app, host=args.host, port=args.port, log_level="warning"))
    if args.exit_with_parent:
        threading.Thread(target=_exit_with_parent, args=(server,), daemon=True).start()
    server.run()
    return 0


def _exit_with_parent(server) -> None:
    """The desktop app holds our standard input open; it closes when the app quits, however that happens."""
    if sys.platform == "win32":
        # A pending read on the pipe would hang the worker processes that start meanwhile, so look at it instead.
        import _winapi
        import msvcrt

        pipe = msvcrt.get_osfhandle(sys.stdin.fileno())
        with contextlib.suppress(OSError):
            while True:
                _winapi.PeekNamedPipe(pipe, 0)
                time.sleep(0.5)
    else:
        while sys.stdin.buffer.read(1024):
            pass
    server.should_exit = True
    time.sleep(6)  # finish the running page if that is quick; saved pages are kept either way
    for child in multiprocessing.active_children():
        child.terminate()
    os._exit(0)
