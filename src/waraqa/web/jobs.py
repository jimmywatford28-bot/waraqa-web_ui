"""Jobs: uploaded documents, their saved pages, and the single background thread that runs them."""

from __future__ import annotations

import contextlib
import copy
import itertools
import json
import logging
import os
import queue
import re
import shutil
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path, PurePosixPath
from typing import Any

from ..book.convert import BOOK_MODELS, ModelPaths, load_models_from_paths
from ..book.export import DEFAULT_PAGE_SEPARATOR
from ..book.roles import Role
from ..book.source import IMAGE_SUFFIXES, iter_pages, parse_page_range
from ..ocr import AUX_HUB_REPO, DEFAULT_VERSION, HUB_REPO, LINE_FINDER, Waraqa, hub_config
from . import engine

log = logging.getLogger(__name__)
SUFFIXES = {".pdf", *IMAGE_SUFFIXES}
VERSIONS = tuple(dict.fromkeys((DEFAULT_VERSION, "v1", "v1-int8")))
MAX_WORKERS = max(1, os.cpu_count() or 1)
MAX_PAGE = 100_000
JOB_ID = re.compile(r"[0-9a-f]{32}")
RESUMABLE = {"paused", "failed", "completed_with_errors"}
OUTPUT_ORDER = ("book.epub", "book.docx", "searchable.pdf", "book.md", "book.html", "book.txt", "book.jsonl")
EXCLUDABLE = {
    "exclude_headers": Role.HEADER,
    "exclude_headings": Role.HEADING,
    "exclude_footnotes": Role.FOOTNOTE,
    "exclude_marginalia": Role.MARGINALIA,
}
EXPORT_SETTINGS = (*EXCLUDABLE, "page_breaks", "page_separator")  # can change without reading the pages again
LINE_OUTPUTS = ("lines.txt", "lines.jsonl")


class BadRequest(ValueError):
    """The request cannot be carried out; the message is shown to the user."""


class ModelsUnavailable(RuntimeError):
    """No document of the job can be read."""


@dataclass(frozen=True)
class ModelOptions:
    """Local model files."""

    model_dir: Path | None = None
    model: Path | None = None
    layout_model: Path | None = None


# Verse halves and table cells also need their partner or grid, which one role cannot give.
CHOOSABLE = ("body", "heading", "footnote", "marginalia", "header", "pagenum", "matn", "sharh", "caption", "other")


@dataclass(frozen=True)
class Settings:
    mode: str = "book"  # "book": whole pages; "lines": every image is one text line
    version: str = DEFAULT_VERSION
    pages: str = ""
    title: str = ""
    combine: bool = False
    workers: int = 1
    english: bool = True
    page_breaks: bool = False
    page_separator: str = DEFAULT_PAGE_SEPARATOR
    layout_threshold: float = 0.3
    crop: bool = True
    split: bool = True
    exclude_headers: bool = False
    exclude_headings: bool = False
    exclude_footnotes: bool = False
    exclude_marginalia: bool = False

    @property
    def excluded_roles(self) -> set[Role]:
        return {role for name, role in EXCLUDABLE.items() if getattr(self, name)}

    @classmethod
    def parse(cls, raw: object) -> Settings:
        if not isinstance(raw, dict):
            raise BadRequest("settings must be a JSON object")
        unknown = set(raw) - {f.name for f in fields(cls)}
        if unknown:
            raise BadRequest(f"unknown settings: {', '.join(sorted(map(str, unknown)))}")
        for f in fields(cls):
            value = raw.get(f.name, f.default)
            kinds = (int, float) if isinstance(f.default, float) else (type(f.default),)
            if not isinstance(value, kinds) or (isinstance(value, bool) and not isinstance(f.default, bool)):
                raise BadRequest(f"invalid value for {f.name}")
        s = cls(**raw)
        if s.mode not in ("book", "lines"):
            raise BadRequest("mode must be 'book' or 'lines'")
        if s.version not in VERSIONS:
            raise BadRequest(f"version must be one of {', '.join(VERSIONS)}")
        if not 1 <= s.workers <= MAX_WORKERS:
            raise BadRequest(f"workers must be between 1 and {MAX_WORKERS}")
        if not 0.05 <= s.layout_threshold <= 0.95:
            raise BadRequest("layout_threshold must be between 0.05 and 0.95")
        if re.search(r"[{}]", re.sub(r"\{(page|printed_page)\}", "", s.page_separator)):
            raise BadRequest("page_separator supports only {page} and {printed_page}")
        s.page_list()
        return s

    def page_list(self) -> list[int] | None:
        if not self.pages.strip():
            return None
        if any(len(n) > 7 or int(n) > MAX_PAGE for n in re.findall(r"\d+", self.pages)):
            raise BadRequest(f"page numbers above {MAX_PAGE} are not supported")
        try:
            return parse_page_range(self.pages)
        except ValueError as exc:
            raise BadRequest(str(exc)) from exc


def _hub_repos(auxiliary: bool) -> tuple[str, ...]:
    return (HUB_REPO, AUX_HUB_REPO) if auxiliary else (HUB_REPO,)


def _find_model(name: str, options: ModelOptions, *, auxiliary: bool) -> str | None:
    """Path of a model file already on this computer. Never uses the network."""
    from huggingface_hub import try_to_load_from_cache

    if (folder := options.model_dir) is not None:
        # The layout of the model repository, or all files directly in the folder.
        for path in (folder / name, folder / Path(name).name):
            if path.is_file():
                return str(path)
    for cache in (None, folder) if folder is not None else (None,):
        for repo in _hub_repos(auxiliary):
            if isinstance(found := try_to_load_from_cache(repo, name, cache_dir=cache), str):
                return found
    return None


def _download_model(name: str, options: ModelOptions, *, auxiliary: bool) -> str:
    """Download into the chosen models folder when it can be written, else into the Hugging Face cache."""
    from huggingface_hub import hf_hub_download

    folder = options.model_dir if options.model_dir and os.access(options.model_dir, os.W_OK) else None
    repos = _hub_repos(auxiliary)
    for repo in repos[:-1]:
        try:
            return hf_hub_download(repo, name, local_dir=folder)
        except Exception:
            log.info("%s is not available from %s", name, repo)
    return hf_hub_download(repos[-1], name, local_dir=folder)


def model_names(settings: Settings) -> dict[str, str]:
    names = {"reader": f"models/{settings.version}.onnx"}
    if settings.mode == "lines":
        return names | {"lines": LINE_FINDER}
    return names | {k: v for k, v in BOOK_MODELS.items() if k != "english" or settings.english}


def model_files(settings: Settings, options: ModelOptions) -> dict[str, str | None]:
    """Local path of every model file the settings need, or None where it would be downloaded."""
    given = {"reader": options.model, "layout": options.layout_model}
    return {
        key: (str(path) if path.is_file() else None)
        if (path := given.get(key)) is not None
        else _find_model(name, options, auxiliary=key != "reader")
        for key, name in model_names(settings).items()
    }


def safe_name(name: str) -> str:
    """File name of an upload without folders or characters some systems reject."""
    leaf = re.sub(r'[\x00-\x1f\x7f<>:"/\\|?*]', "_", re.split(r"[\\/]", name)[-1]).strip(" .")
    suffix = Path(leaf).suffix
    stem = leaf[: len(leaf) - len(suffix)]
    while len((stem + suffix).encode("utf-8", "ignore")) > 180:
        stem = stem[:-1]
    return (stem or "document") + suffix


def safe_title(title: str) -> str:
    return re.sub(r'[\x00-\x1f\x7f<>:"/\\|?*]', "_", title).strip(" .")[:80].strip(" .") or "document"


def output_name(title: str, name: str) -> str:
    """Name of an export outside the app: the document's title instead of ``book``."""
    return safe_title(title) + ("-searchable.pdf" if name == "searchable.pdf" else Path(name).suffix)


def write_json(path: Path, data: object) -> None:
    """Replace a file as a whole. Sync and antivirus programs on Windows can hold it for a moment."""
    partial = path.with_suffix(".tmp")
    partial.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    for wait in (0.05, 0.2, 0.5, 1, None):
        try:
            os.replace(partial, path)
            return
        except PermissionError:
            if wait is None:
                raise
            time.sleep(wait)


def interrupted(job: dict[str, Any]) -> dict[str, Any]:
    """A job as it was saved, without the work that ended with the app."""
    if job["status"] in ("queued", "running"):
        job.update(status="paused", message="interrupted")
        for doc in job["docs"]:
            if doc["status"] in ("queued", "running"):
                doc["status"] = "paused"
    return job


def packed(job: dict[str, Any]) -> dict[str, Any]:
    """A job as it is saved: in a portable project, without places that are only right on this computer."""
    if not (root := job.get("portable")):
        return job
    docs = [dict(doc) for doc in job["docs"]]
    for doc in docs:
        if doc.get("folder"):
            doc["folder"] = Path(doc["folder"]).relative_to(root).as_posix()
    return {k: v for k, v in job.items() if k not in ("portable", "output_dir")} | {"docs": docs}


def _inside(path: object) -> PurePosixPath:
    """A relative path from a project file, which can come from anywhere: it must not lead out of the project."""
    if not isinstance(path, str) or "\x00" in path:
        raise ValueError("bad path")
    found = PurePosixPath(path)
    if not found.parts or found.is_absolute() or ".." in found.parts:
        raise ValueError("bad path")
    if os.name == "nt" and any(c in path for c in ":\\"):
        raise ValueError("a path that Windows cannot have")
    return found


def unpacked(raw: dict[str, Any], root: Path, project: str) -> dict[str, Any]:
    """The reverse of ``packed`` for a project that is now in ``root``."""
    path = _inside(raw["path"])
    settings = asdict(Settings.parse(raw["settings"]))
    docs = [dict(doc) for doc in raw["docs"]]
    if len(docs) != 1:
        raise ValueError("a book of a project is one document")
    for doc in docs:
        doc["files"] = [str(path)]
        if doc.get("folder"):
            doc["folder"] = str(root / _inside(doc["folder"]))
        if not all(re.fullmatch(r"p\d{4,}", i) for i in (*doc["done"], *(p["id"] for p in doc["pages"]))):
            raise ValueError("bad page")
    known = {k: raw[k] for k in ("id", "created", "status", "message", "size", "exporting") if k in raw}
    return interrupted(
        known
        | {
            "project": project,
            "path": str(path),
            "reviewed": raw.get("reviewed") is True,
            "settings": settings,
            "docs": docs,
            "portable": str(root),
            "output_dir": str(root / path.parent),
        }
    )


def folder_path(value: object, key: str) -> Path | None:
    """The full path of a folder typed or chosen by the user, or None when left empty."""
    if not isinstance(value, str) or "\x00" in value:
        raise BadRequest(f"invalid {key}")
    if not (value := value.strip().strip('"')):
        return None
    try:
        path = Path(value).expanduser()
        if not path.is_absolute():
            raise BadRequest(f"give the full path of the folder: {value}")
        return path.resolve()
    except (OSError, RuntimeError) as exc:
        raise BadRequest(f"this folder cannot be used: {value}") from exc


def check_folder(path: Path, *, create: bool) -> None:
    """Refuse a folder that is not there or, when it is for results (``create``), cannot be made or written to."""
    try:
        if create:
            path.mkdir(parents=True, exist_ok=True)
        if not path.is_dir():
            raise BadRequest(f"folder not found: {path}")
        if create and not os.access(path, os.W_OK):
            raise BadRequest(f"files cannot be saved in this folder: {path}")
    except OSError as exc:
        raise BadRequest(f"this folder cannot be used: {path} ({exc.strerror})") from exc


class JobStore:
    def __init__(self, root: Path, options: ModelOptions | None = None, output_dir: Path | None = None) -> None:
        self.root = root.expanduser().resolve() / "jobs"
        self.root.mkdir(parents=True, exist_ok=True)
        self._default_options = options or ModelOptions()
        self._default_output = output_dir.expanduser().resolve() if output_dir else None
        self.folders = {"model_dir": "", "output_dir": ""}  # chosen in the page; empty: the command line's
        with contextlib.suppress(OSError, ValueError):
            saved = json.loads(self._folders_file.read_text(encoding="utf-8"))
            self.folders |= {k: saved[k] for k in self.folders if isinstance(saved.get(k), str)}
        self._lock = threading.RLock()
        self._jobs: dict[str, dict[str, Any]] = {}
        self._dirs: dict[str, Path] = {}  # jobs kept elsewhere: in the folder of their project
        self.bases: dict[str, list[Path]] = {}  # project: folders where its PDFs can be, best first
        self._stop: set[str] = set()
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._exports: deque[str] = deque()  # finished jobs to export again, ahead of the queue
        self._thread: threading.Thread | None = None
        self._cache: tuple[object, Any] | None = None
        self._not_offered: set[tuple[str, Path | None]] = set()
        self._load_saved()

    # ---------------------------------------------------------------- lifecycle

    def _load_saved(self) -> None:
        for path in self.root.glob("*/job.json"):
            try:
                job = json.loads(path.read_text(encoding="utf-8"))
                if job["id"] != path.parent.name or not JOB_ID.fullmatch(job["id"]):
                    continue
            except (OSError, ValueError, KeyError, TypeError):
                log.warning("skipping unreadable job %s", path)
                continue
            self._jobs[job["id"]] = interrupted(job)

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="waraqa-jobs", daemon=True)
        self._thread.start()

    def close(self) -> None:
        with self._lock:
            self._stop.update(self._jobs)
        self._queue.put(None)
        if self._thread is not None:
            self._thread.join(timeout=5)

    # ---------------------------------------------------------------- folders

    @property
    def _folders_file(self) -> Path:
        return self.root.parent / "folders.json"

    @property
    def options(self) -> ModelOptions:
        if not self.folders["model_dir"]:
            return self._default_options
        return replace(self._default_options, model_dir=Path(self.folders["model_dir"]))

    @property
    def output_dir(self) -> Path | None:
        return Path(self.folders["output_dir"]) if self.folders["output_dir"] else self._default_output

    def set_folders(self, raw: object) -> None:
        if not isinstance(raw, dict) or not set(raw) <= set(self.folders):
            raise BadRequest("expected model_dir and output_dir")
        chosen = dict(self.folders)
        for key, value in raw.items():
            path = folder_path(value, key)
            if path is not None:
                check_folder(path, create=key == "output_dir")
            chosen[key] = str(path or "")
        with self._lock:
            write_json(self._folders_file, chosen)
            self.folders = chosen

    def _publish(self, job: dict[str, Any], k: int, doc: dict[str, Any]) -> None:
        """Copy the exports to the chosen output folder, in a folder of their own that is reused on updates."""
        if "gone" in job:
            return
        # A project repeats the folders of its input; other jobs share one output folder.
        target = Path(job["output_dir"]) if job.get("output_dir") else self.output_dir
        out = self.doc_dir(job["id"], k) / "out"
        wanted = [n for n in (*OUTPUT_ORDER, *LINE_OUTPUTS) if (out / n).is_file()]
        if target is None or not wanted:
            return
        try:
            folder = Path(doc["folder"]) if doc.get("folder") else None
            if folder is None or folder.parent != target or not folder.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                title = safe_title(doc["name"])
                for n in itertools.count(1):
                    folder = target / (title if n == 1 else f"{title} ({n})")
                    if job.get("output_dir"):
                        # "a/book" may already be there for the PDFs of an input folder with that name.
                        folder.mkdir(exist_ok=True)
                        names = [output_name(doc["name"], name) for name in OUTPUT_ORDER]
                        if not any((folder / name).exists() for name in (*names, "assets")):
                            break
                        continue
                    with contextlib.suppress(FileExistsError):
                        folder.mkdir()
                        break
                self._update(job, doc, folder=str(folder))
            for name in wanted:
                shutil.copyfile(out / name, folder / output_name(doc["name"], name))
            if (out / "assets").is_dir():
                shutil.copytree(out / "assets", folder / "assets", dirs_exist_ok=True)
            if job.get("portable"):
                (out / "searchable.pdf").unlink(missing_ok=True)  # see output_file
        except OSError as exc:
            log.exception("exports of %s could not be copied", doc["name"])
            reason = exc.strerror or type(exc).__name__
            self._update(job, doc, error=f"The files could not be saved in {target} ({reason}).")

    # ---------------------------------------------------------------- requests

    def create(self, uploads: Sequence[tuple[str, Callable[[Path], None]]], settings: Settings) -> dict[str, Any]:
        """``uploads``: (file name, function saving the content to a path)."""
        if not uploads:
            raise BadRequest("choose at least one file")
        names = [safe_name(name) for name, _ in uploads]
        for name in names:
            suffix = Path(name).suffix.lower()
            if suffix not in SUFFIXES:
                raise BadRequest(f"{name}: not a PDF or a supported image")
            if settings.mode == "lines" and suffix == ".pdf":
                raise BadRequest(f"{name}: line mode reads images only; use book mode for PDFs")
        job_id = uuid.uuid4().hex
        folder = self.root / job_id
        try:
            files = []
            for k, (name, (_, save)) in enumerate(zip(names, uploads)):
                target = folder / "input" / f"{k:04d}" / name
                target.parent.mkdir(parents=True)
                save(target)
                files.append(f"input/{k:04d}/{name}")
            together = settings.mode == "lines" or settings.combine
            groups = [files] if together else [[f] for f in files]
            docs = [(self._doc_name(group, settings, len(groups)), group) for group in groups]
            self.add(job_id, docs, settings)
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        self._queue.put(job_id)
        return self.snapshot(job_id)

    def add(
        self,
        job_id: str,
        docs: Sequence[tuple[str, list[str]]],
        settings: Settings,
        *,
        folder: Path | None = None,
        **extra: Any,
    ) -> None:
        """Save a new job; ``docs``: (name, files), the files relative to the job's folder."""
        if folder is not None:
            self._dirs[job_id] = folder
        job = {
            "id": job_id,
            "created": time.time(),
            "status": "queued",
            "message": "",
            "settings": asdict(settings),
            "docs": [
                {"name": name, "files": files, "status": "queued", "error": "", "pages": [], "done": []}
                for name, files in docs
            ],
            **extra,
        }
        with self._lock:
            self._save(job)
            self._jobs[job_id] = job

    def enqueue(self, job_ids: Sequence[str]) -> None:
        for job_id in job_ids:
            self._queue.put(job_id)

    @staticmethod
    def _doc_name(group: list[str], settings: Settings, groups: int) -> str:
        stem = Path(group[0]).stem
        if settings.mode == "lines":
            return stem if len(group) == 1 else f"{stem} +{len(group) - 1}"
        return settings.title.strip() if settings.title.strip() and groups == 1 else stem

    def _get(self, job_id: str) -> dict[str, Any]:
        job = self._jobs.get(job_id)
        if job is None:
            raise KeyError(job_id)
        return job

    def stop(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            job = self._get(job_id)
            if job["status"] == "queued" and not job.get("exporting"):
                self._pause(job)
            elif job["status"] in ("queued", "running"):
                self._stop.add(job_id)
                job["message"] = "stopping"
        return self.snapshot(job_id)

    def resume(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            job = self._get(job_id)
            if job["status"] not in RESUMABLE:
                raise BadRequest("only paused or failed jobs can be resumed")
            self._stop.discard(job_id)
            job.update(status="queued", message="")
            for doc in job["docs"]:
                if doc["status"] != "complete":
                    doc.update(status="queued", error="")
            self._save(job)
        self._queue.put(job_id)
        return self.snapshot(job_id)

    @staticmethod
    def check_export(raw: object) -> dict[str, Any]:
        if not isinstance(raw, dict) or not set(raw) <= set(EXPORT_SETTINGS):
            raise BadRequest(f"only these settings can change: {', '.join(EXPORT_SETTINGS)}")
        Settings.parse(raw)
        return raw

    def export(self, job_id: str, raw: object) -> dict[str, Any]:
        """Make the exports of a finished job again with other export settings, from the saved pages.

        This does not wait for the queue, only for the page being read now.
        """
        raw = self.check_export(raw)
        with self._lock:
            job = self._get(job_id)
            if job["settings"]["mode"] != "book" or job["status"] not in ("complete", "completed_with_errors"):
                raise BadRequest("only finished book jobs can be exported again")
            job["settings"] = asdict(Settings.parse({**job["settings"], **raw}))
            self._stop.discard(job_id)
            job.update(status="queued", message="", exporting=True)
            for doc in job["docs"]:
                if doc["status"] == "complete":
                    doc.update(status="queued", error="")
            self._save(job)
        self._exports.append(job_id)
        self._queue.put(job_id)  # wakes the thread when it is idle
        return self.snapshot(job_id)

    def set_export(self, job_id: str, raw: object) -> None:
        """Export settings for a job in any state: finished files are made again, others follow when they are read."""
        raw = self.check_export(raw)
        with self._lock:
            job = self._get(job_id)
            if job["status"] in ("complete", "completed_with_errors"):
                self.export(job_id, raw)
            else:
                self._update(job, settings=asdict(Settings.parse({**job["settings"], **raw})))

    def set_reviewed(self, job_id: str, raw: object) -> dict[str, Any]:
        """Tick off a checked document. Corrections that are not in its files yet are added to them."""
        if not isinstance(raw, dict) or set(raw) != {"reviewed"} or not isinstance(raw["reviewed"], bool):
            raise BadRequest("expected reviewed: true or false")
        with self._lock:
            job = self._get(job_id)
            self._update(job, reviewed=raw["reviewed"])
            finished = job["status"] in ("complete", "completed_with_errors")
            if raw["reviewed"] and finished and any(d.get("edited") for d in job["docs"]):
                return self.export(job_id, {})
        return self.snapshot(job_id)

    def delete(self, job_id: str) -> None:
        with self._lock:
            if self._get(job_id)["status"] in ("queued", "running"):
                raise BadRequest("pause the job before deleting it")
            del self._jobs[job_id]
            folder = self.job_dir(job_id)
            self._dirs.pop(job_id, None)
        shutil.rmtree(folder, ignore_errors=True)

    def list(self) -> list[dict[str, Any]]:
        with self._lock:
            single = (j for j in self._jobs.values() if not j.get("project"))
            jobs = sorted(single, key=lambda j: -j["created"])
            return [
                {
                    "id": j["id"],
                    "created": j["created"],
                    "status": j["status"],
                    "mode": j["settings"]["mode"],
                    "names": [d["name"] for d in j["docs"]],
                    "completed_pages": sum(len(d["done"]) for d in j["docs"]),
                    "total_pages": sum(len(d["pages"]) for d in j["docs"]),
                }
                for j in jobs
            ]

    def books(self, job_ids: Sequence[str]) -> Sequence[dict[str, Any]]:
        """Short state of the jobs of a project, without their pages."""
        with self._lock:
            found = [self._jobs[i] for i in job_ids if i in self._jobs]
            return [
                {
                    "job": j["id"],
                    "path": j["path"],
                    "status": "complete" if j.get("exporting") else j["status"],
                    "stopping": j["id"] in self._stop,
                    "completed_pages": len(d["done"]),
                    "total_pages": len(d["pages"]),
                    "reviewed": j["reviewed"],
                    "edited": bool(d.get("edited")),
                    "error": d["error"] or (j["message"] if j["status"] == "failed" else ""),
                    "folder": d.get("folder", ""),
                }
                for j in found
                for d in j["docs"][:1]
            ]

    def snapshot(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            job = copy.deepcopy(self._get(job_id))
        for k, doc in enumerate(job["docs"]):
            done = set(doc.pop("done"))
            doc.pop("files")
            doc["total_pages"] = len(doc["pages"])
            doc["completed_pages"] = len(done)
            doc["pages"] = [p for p in doc["pages"] if p["id"] in done]
            wanted = LINE_OUTPUTS if job["settings"]["mode"] == "lines" else OUTPUT_ORDER
            doc["files"] = [
                {"name": n, "size": path.stat().st_size}
                for n in wanted
                if (path := self.output_file(job_id, k, n)).is_file()
            ]
        job["total_pages"] = sum(d["total_pages"] for d in job["docs"])
        job["completed_pages"] = sum(d["completed_pages"] for d in job["docs"])
        return job

    def doc_dir(self, job_id: str, doc: int) -> Path:
        with self._lock:
            if not 0 <= doc < len(self._get(job_id)["docs"]):
                raise KeyError(doc)
        return self.job_dir(job_id) / f"doc{doc:04d}"

    def job_dir(self, job_id: str) -> Path:
        return self._dirs.get(job_id, self.root / job_id)

    def output_file(self, job_id: str, doc: int, name: str) -> Path:
        """An export. A project keeps its searchable PDFs, as big as the scans, only once: with the results."""
        path = self.doc_dir(job_id, doc) / "out" / name
        with self._lock:
            job = self._get(job_id)
            folder = job["docs"][doc].get("folder")
            if name == "searchable.pdf" and job.get("portable") and folder and not path.is_file():
                return Path(folder) / output_name(job["docs"][doc]["name"], name)
        return path

    def inputs(self, job: dict[str, Any], doc: dict[str, Any]) -> list[Path]:
        bases = self.bases.get(job.get("project", ""), [])
        if not bases:
            return [self.job_dir(job["id"]) / f for f in doc["files"]]
        places = [base / job["path"] for base in bases]
        return [next((p for p in places if self._usable(job, doc, p)), places[-1])]

    @staticmethod
    def _usable(job: dict[str, Any], doc: dict[str, Any], path: Path) -> bool:
        """Whether a PDF is there. Once pages were read, a file of another size is another file."""
        try:
            return path.is_file() and (not doc["done"] or "size" not in job or path.stat().st_size == job["size"])
        except OSError:
            return False

    def missing_inputs(self, job_ids: Sequence[str]) -> int:
        with self._lock:
            found = [self._jobs[i] for i in job_ids if i in self._jobs]
        return sum(not self._usable(j, d, p) for j in found for d in j["docs"] for p in self.inputs(j, d))

    def adopt(self, job: dict[str, Any], folder: Path) -> None:
        """Take in a job of a project that keeps its data in its own folder."""
        with self._lock:
            self._dirs[job["id"]] = folder
            self._jobs[job["id"]] = job

    def release(self, job_ids: Sequence[str]) -> None:
        """Let go of jobs without deleting them. One that is being read stops, and saves nothing more."""
        with self._lock:
            for job_id in job_ids:
                if (job := self._jobs.pop(job_id, None)) is not None:
                    job["gone"] = True
                self._dirs.pop(job_id, None)
                self._stop.discard(job_id)

    def locked(self) -> threading.RLock:
        """While held, nothing in the jobs changes."""
        return self._lock

    def paths(self, job_ids: Sequence[str]) -> Sequence[str]:
        with self._lock:
            return [self._jobs[i]["path"] for i in job_ids if i in self._jobs]

    def raw(self, job_ids: Sequence[str]) -> Sequence[tuple[str, dict[str, Any]]]:
        """Copies of the saved form of jobs."""
        with self._lock:
            return [(i, copy.deepcopy(self._jobs[i])) for i in job_ids if i in self._jobs]

    def busy(self, job_ids: Sequence[str]) -> bool:
        with self._lock:
            return any(self._jobs[i]["status"] in ("queued", "running") for i in job_ids if i in self._jobs)

    def page_record(self, job_id: str, doc: int, page_id: str) -> Path:
        """Final record of a page (after the whole-book corrections) when there is one, else its checkpoint."""
        work = self.doc_dir(job_id, doc) / "work"
        final = work / "final" / f"{page_id}.json"
        return final if final.is_file() else engine.checkpoint(work, page_id)

    def roles(self, job_id: str, doc: int) -> dict[str, dict[int, Role]]:
        """Line roles chosen by the user: page id, line number, role."""
        path = self.doc_dir(job_id, doc) / "work" / "roles.json"
        with self._lock:
            saved = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        return {page: {int(i): Role(role) for i, role in lines.items()} for page, lines in saved.items()}

    def set_roles(self, job_id: str, doc: int, page_id: str, raw: object) -> None:
        """Change the role of lines of a page (null: back to the detected role). Exports follow at the next export."""
        if not isinstance(raw, dict) or not raw:
            raise BadRequest("expected line numbers and roles")
        with self._lock:
            job = self._get(job_id)
            folder = self.doc_dir(job_id, doc)
            if job["settings"]["mode"] != "book":
                raise BadRequest("text lines have no roles")
            if page_id not in job["docs"][doc]["done"]:
                raise KeyError(page_id)
            page = engine.load_page(self.page_record(job_id, doc, page_id))
            fixed = engine.fixed_lines(page)
            saved = self.roles(job_id, doc)
            chosen = saved.setdefault(page_id, {})
            for key, role in raw.items():
                if not (key.isascii() and key.isdigit() and int(key) < len(page.lines)):
                    raise BadRequest(f"no line {key} on this page")
                if role is not None and role not in CHOOSABLE:
                    raise BadRequest(f"the role must be one of {', '.join(CHOOSABLE)}")
                if int(key) in fixed:
                    raise BadRequest("this line is part of a picture or table")
                if role is None or role == page.lines[int(key)].role:
                    chosen.pop(int(key), None)
                else:
                    chosen[int(key)] = Role(role)
            path = folder / "work" / "roles.json"
            write_json(path, {k: v for k, v in saved.items() if v})
            self._update(job, job["docs"][doc], edited=True)

    def excluded_roles(self, job_id: str) -> set[Role]:
        with self._lock:
            return Settings(**self._get(job_id)["settings"]).excluded_roles

    # ---------------------------------------------------------------- background thread

    def _save(self, job: dict[str, Any]) -> None:
        if "gone" in job:
            return
        folder = self.job_dir(job["id"])
        folder.mkdir(exist_ok=True)
        write_json(folder / "job.json", packed(job))

    def _update(self, job: dict[str, Any], target: dict[str, Any] | None = None, **values: Any) -> None:
        with self._lock:
            (job if target is None else target).update(values)
            self._save(job)

    def _loop(self) -> None:
        while (job_id := self._queue.get()) is not None:
            self._run_exports()
            self._attempt(job_id)

    def _run_exports(self) -> None:
        """Called between jobs and between pages: PDFium allows one thread only, so exports share this one."""
        while self._exports:
            self._attempt(self._exports.popleft())

    def _attempt(self, job_id: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job["status"] != "queued":
                return
        try:
            if job_id in self._stop:
                self._pause(job)
                return
            self._run(job)
        except Exception as exc:
            log.exception("job %s failed", job_id)
            with self._lock:
                for doc in job["docs"]:
                    if doc["status"] in ("queued", "running"):
                        doc["status"] = "paused"
                with contextlib.suppress(OSError):  # the disk itself can be what failed
                    self._update(job, status="failed", message=str(exc) or type(exc).__name__, exporting=False)
                if isinstance(exc, (ModelsUnavailable, OSError)) and job.get("project"):  # the next would fail as well
                    for other in self._jobs.values():
                        if other.get("project") == job["project"] and other["status"] == "queued":
                            with contextlib.suppress(OSError):
                                self._pause(other)

    def _pause(self, job: dict[str, Any]) -> None:
        with self._lock:
            self._stop.discard(job["id"])
            for doc in job["docs"]:
                if doc["status"] in ("queued", "running"):
                    doc["status"] = "paused"
            self._update(job, status="paused", message="", exporting=False)

    def _models(self, job: dict[str, Any], settings: Settings, load: Callable[[dict[str, str | None]], Any]) -> Any:
        """Find or download the model files and load them; the last used models stay in memory."""
        self._update(job, message="loading_models")
        options = self.options
        try:
            files = model_files(settings, options)
            missing = [k for k, path in files.items() if path is None]
            if "reader" in missing and options.model is None:
                hub_config()
            for key in missing:
                if (given := {"reader": options.model, "layout": options.layout_model}.get(key)) is not None:
                    raise FileNotFoundError(given)
                name = model_names(settings)[key]
                if (name, options.model_dir) in self._not_offered:
                    continue
                try:
                    files[key] = _download_model(name, options, auxiliary=key != "reader")
                except Exception:
                    if key != "tables":  # the only model the pipeline can do without
                        raise
                    log.warning("table model not available: tables are read from text positions")
                    self._not_offered.add((name, options.model_dir))
            cache_key = (settings.mode, settings.workers > 1, tuple(files.items()))
            if self._cache is None or self._cache[0] != cache_key:
                self._cache = None
                self._cache = (cache_key, load(files))
        except Exception as exc:
            log.exception("models could not be loaded")
            raise ModelsUnavailable(
                "The OCR models could not be loaded. They are downloaded once from huggingface.co, which needs an "
                f"internet connection, or read from the models folder. ({type(exc).__name__}: {exc})"
            ) from exc
        self._update(job, message="stopping" if job["id"] in self._stop else "")
        return self._cache[1]

    def _run(self, job: dict[str, Any]) -> None:
        settings = Settings(**job["settings"])
        self._update(job, status="running", message="")
        read = self._read_lines if settings.mode == "lines" else self._read_book
        for k, doc in enumerate(job["docs"]):
            if doc["status"] != "queued":
                continue
            if job["id"] in self._stop:
                break
            self._update(job, doc, status="running", error="")
            try:
                read(job, k, doc, settings)
            except ModelsUnavailable:
                raise
            except Exception as exc:
                log.exception("document %s failed", doc["name"])
                self._update(job, doc, status="failed", error=str(exc) or type(exc).__name__)
            self._publish(job, k, doc)
        states = {d["status"] for d in job["docs"]}
        if states <= {"complete", "failed"}:
            self._stop.discard(job["id"])
            final = "complete" if "failed" not in states else "failed" if len(states) == 1 else "completed_with_errors"
            self._update(job, status=final, message="", exporting=False)
        else:
            self._pause(job)

    def _read_book(self, job: dict[str, Any], k: int, doc: dict[str, Any], settings: Settings) -> None:
        work = self.doc_dir(job["id"], k) / "work"
        inputs = self.inputs(job, doc)
        absent = next((path for path in inputs if not self._usable(job, doc, path)), None)
        tasks = [] if absent else engine.plan(inputs, settings.page_list(), work)
        read = [i for i in (p["id"] for p in doc["pages"]) if engine.checkpoint(work, i).is_file()]
        if tasks and read and job.get("project"):
            source = engine.load_page(engine.checkpoint(work, read[0])).source
            if source is not None and source.sha256 != tasks[0].sha256:
                absent = inputs[0]
        if absent is None:
            pages = [{"id": t.page_id, "source": Path(t.path).name, "number": t.number} for t in tasks]
            saved = [t.page_id for t in tasks if engine.checkpoint(work, t.page_id).is_file()]
        elif doc["pages"] and len(read) == len(doc["pages"]):
            tasks, pages, saved = [], doc["pages"], read  # the exports are made from the saved pages
        elif absent.is_file():
            raise ValueError(f"{absent} is not the file that was read before. Put the original back, then resume.")
        else:
            raise ValueError(f"{absent} was moved or deleted. Put it back, then resume.")
        self._update(job, doc, pages=pages, done=saved)

        def done(page_id: str) -> None:
            with self._lock:
                doc["done"].append(page_id)
                self._save(job)

        def stopping() -> bool:
            self._run_exports()
            return job["id"] in self._stop or "gone" in job

        def load(files: dict[str, str | None]) -> Any:
            paths = ModelPaths(**{"english": None, **files})  # type: ignore[arg-type]
            return paths if settings.workers > 1 else load_models_from_paths(paths)

        already = set(saved)
        todo = [t for t in tasks if t.page_id not in already]
        try:
            if todo:
                models = self._models(job, settings, load)
                if settings.workers > 1:
                    engine.run_pages_parallel(
                        todo, models, settings.layout_threshold, settings.workers, done=done, stopping=stopping
                    )
                else:
                    engine.set_layout_threshold(models, settings.layout_threshold)
                    engine.run_pages(todo, models, done=done, stopping=stopping)
        finally:
            finished = [p["id"] for p in pages if p["id"] in set(doc["done"])]
            if finished and "gone" not in job:  # also after a pause or an error, so finished pages can be downloaded
                current = None
                while current != (current := Settings(**job["settings"])):  # it can change while the files are made
                    self._update(job, doc, edited=False)  # a role changed from here on waits for the next export
                    engine.assemble(
                        work,
                        self.doc_dir(job["id"], k) / "out",
                        finished,
                        doc["name"],
                        page_breaks=current.page_breaks,
                        separator=current.page_separator,
                        exclude=current.excluded_roles,
                        roles=self.roles(job["id"], k),
                        pdf=None if not job.get("project") else str(inputs[0].resolve() if not absent else job["path"]),
                        searchable=absent is None,
                    )
        self._update(job, doc, status="complete" if len(finished) == len(pages) else "paused")

    def _read_lines(self, job: dict[str, Any], k: int, doc: dict[str, Any], settings: Settings) -> None:
        folder = self.doc_dir(job["id"], k)
        for name in ("work/previews", "work/pages", "out"):
            (folder / name).mkdir(parents=True, exist_ok=True)
        ids = [f"p{n:04d}" for n in range(1, len(doc["files"]) + 1)]
        self._update(
            job, doc, pages=[{"id": i, "source": Path(f).name, "number": None} for i, f in zip(ids, doc["files"])]
        )
        ocr = self._models(job, settings, lambda files: Waraqa(files["reader"], lines=files["lines"]))
        for page_id, file in zip(ids, doc["files"]):
            if page_id in doc["done"]:
                continue
            if job["id"] in self._stop:
                break
            path = self.job_dir(job["id"]) / file
            image = next(iter_pages(path)).image
            result = ocr.recognize([image], crop=settings.crop, split=settings.split)[0]
            engine.save_preview(image, folder / "work/previews" / f"{page_id}.jpg")
            record = {"file": path.name, "text": result.text, "confidence": round(result.confidence, 4)}
            engine.checkpoint(folder / "work", page_id).write_text(
                json.dumps(record, ensure_ascii=False), encoding="utf-8"
            )
            with self._lock:
                doc["done"].append(page_id)
                self._save(job)
        records = [
            json.loads(engine.checkpoint(folder / "work", i).read_text(encoding="utf-8"))
            for i in ids
            if i in doc["done"]
        ]
        (folder / "out/lines.txt").write_text("".join(r["text"] + "\n" for r in records), encoding="utf-8")
        (folder / "out/lines.jsonl").write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), encoding="utf-8"
        )
        self._update(job, doc, status="complete" if len(records) == len(ids) else "paused")
