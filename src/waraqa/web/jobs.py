"""Jobs: uploaded documents, their saved pages, and the single background thread that runs them."""

from __future__ import annotations

import copy
import json
import logging
import os
import queue
import re
import shutil
import threading
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any

from ..book.convert import BOOK_MODELS, ModelPaths, load_models_from_paths, resolve_model_paths
from ..book.export import DEFAULT_PAGE_SEPARATOR
from ..book.source import IMAGE_SUFFIXES, iter_pages, parse_page_range
from ..ocr import AUX_HUB_REPO, DEFAULT_VERSION, HUB_REPO, LINE_FINDER, Waraqa
from . import engine

log = logging.getLogger(__name__)
SUFFIXES = {".pdf", *IMAGE_SUFFIXES}
VERSIONS = tuple(dict.fromkeys((DEFAULT_VERSION, "v1", "v1-int8")))
MAX_WORKERS = max(1, os.cpu_count() or 1)
MAX_PAGE = 100_000
JOB_ID = re.compile(r"[0-9a-f]{32}")
RESUMABLE = {"paused", "failed", "completed_with_errors"}
OUTPUT_ORDER = ("book.epub", "book.docx", "searchable.pdf", "book.md", "book.html", "book.txt", "book.jsonl")
LINE_OUTPUTS = ("lines.txt", "lines.jsonl")


class BadRequest(ValueError):
    """The request cannot be carried out; the message is shown to the user."""


@dataclass(frozen=True)
class ModelOptions:
    """Local model files given on the command line."""

    model_dir: Path | None = None
    model: Path | None = None
    layout_model: Path | None = None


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


def _find_model(name: str, options: ModelOptions, *, auxiliary: bool) -> str | None:
    """Path of a model file already on this computer. Never uses the network."""
    from huggingface_hub import try_to_load_from_cache

    if options.model_dir is not None and (options.model_dir / name).is_file():
        return str(options.model_dir / name)
    for repo in (HUB_REPO, AUX_HUB_REPO) if auxiliary else (HUB_REPO,):
        if isinstance(found := try_to_load_from_cache(repo, name), str):
            return found
    return None


def model_files(settings: Settings, options: ModelOptions) -> dict[str, str | None]:
    """Local path of every model file the settings need, or None where it would be downloaded."""
    names = {"reader": f"models/{settings.version}.onnx"}
    if settings.mode == "lines":
        names["lines"] = LINE_FINDER
    else:
        names |= {k: v for k, v in BOOK_MODELS.items() if k != "english" or settings.english}
    given = {"reader": options.model, "layout": options.layout_model}
    return {
        key: (str(path) if path.is_file() else None)
        if (path := given.get(key)) is not None
        else _find_model(name, options, auxiliary=key != "reader")
        for key, name in names.items()
    }


def safe_name(name: str) -> str:
    """File name of an upload without folders or characters some systems reject."""
    leaf = re.sub(r'[\x00-\x1f\x7f<>:"/\\|?*]', "_", re.split(r"[\\/]", name)[-1]).strip(" .")
    suffix = Path(leaf).suffix
    stem = leaf[: len(leaf) - len(suffix)]
    while len((stem + suffix).encode("utf-8", "ignore")) > 180:
        stem = stem[:-1]
    return (stem or "document") + suffix


class JobStore:
    def __init__(self, root: Path, options: ModelOptions | None = None) -> None:
        self.root = root.expanduser().resolve() / "jobs"
        self.root.mkdir(parents=True, exist_ok=True)
        self.options = options or ModelOptions()
        self._lock = threading.RLock()
        self._jobs: dict[str, dict[str, Any]] = {}
        self._stop: set[str] = set()
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._cache: tuple[object, Any] | None = None
        self._paths: dict[tuple[str, bool], ModelPaths] = {}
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
            if job["status"] in ("queued", "running"):
                job.update(status="paused", message="interrupted")
                for doc in job["docs"]:
                    if doc["status"] in ("queued", "running"):
                        doc["status"] = "paused"
            self._jobs[job["id"]] = job

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="waraqa-jobs", daemon=True)
        self._thread.start()

    def close(self) -> None:
        with self._lock:
            self._stop.update(self._jobs)
        self._queue.put(None)
        if self._thread is not None:
            self._thread.join(timeout=5)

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
            job = {
                "id": job_id,
                "created": time.time(),
                "status": "queued",
                "message": "",
                "settings": asdict(settings),
                "docs": [
                    {
                        "name": self._doc_name(group, settings, len(groups)),
                        "files": group,
                        "status": "queued",
                        "error": "",
                        "pages": [],
                        "done": [],
                    }
                    for group in groups
                ],
            }
            with self._lock:
                self._jobs[job_id] = job
                self._save(job)
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        self._queue.put(job_id)
        return self.snapshot(job_id)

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
            if job["status"] in ("queued", "running"):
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

    def delete(self, job_id: str) -> None:
        with self._lock:
            if self._get(job_id)["status"] in ("queued", "running"):
                raise BadRequest("pause the job before deleting it")
            del self._jobs[job_id]
        shutil.rmtree(self.root / job_id, ignore_errors=True)

    def list(self) -> list[dict[str, Any]]:
        with self._lock:
            jobs = sorted(self._jobs.values(), key=lambda j: -j["created"])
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

    def snapshot(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            job = copy.deepcopy(self._get(job_id))
        for k, doc in enumerate(job["docs"]):
            done = set(doc.pop("done"))
            doc.pop("files")
            doc["total_pages"] = len(doc["pages"])
            doc["completed_pages"] = len(done)
            doc["pages"] = [p for p in doc["pages"] if p["id"] in done]
            out = self.doc_dir(job_id, k) / "out"
            wanted = LINE_OUTPUTS if job["settings"]["mode"] == "lines" else OUTPUT_ORDER
            doc["files"] = [{"name": n, "size": (out / n).stat().st_size} for n in wanted if (out / n).is_file()]
        job["total_pages"] = sum(d["total_pages"] for d in job["docs"])
        job["completed_pages"] = sum(d["completed_pages"] for d in job["docs"])
        return job

    def doc_dir(self, job_id: str, doc: int) -> Path:
        with self._lock:
            if not 0 <= doc < len(self._get(job_id)["docs"]):
                raise KeyError(doc)
        return self.root / job_id / f"doc{doc:04d}"

    def page_record(self, job_id: str, doc: int, page_id: str) -> Path:
        """Final record of a page (after the whole-book corrections) when there is one, else its checkpoint."""
        folder = self.doc_dir(job_id, doc)
        final = folder / "out" / "pages" / f"{page_id}.json"
        return final if final.is_file() else engine.checkpoint(folder / "work", page_id)

    # ---------------------------------------------------------------- background thread

    def _save(self, job: dict[str, Any]) -> None:
        folder = self.root / job["id"]
        folder.mkdir(exist_ok=True)
        partial = folder / "job.tmp"
        partial.write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
        os.replace(partial, folder / "job.json")

    def _update(self, job: dict[str, Any], target: dict[str, Any] | None = None, **values: Any) -> None:
        with self._lock:
            (job if target is None else target).update(values)
            self._save(job)

    def _loop(self) -> None:
        while (job_id := self._queue.get()) is not None:
            with self._lock:
                job = self._jobs.get(job_id)
                if job is None or job["status"] != "queued":
                    continue
                if job_id in self._stop:
                    self._pause(job)
                    continue
            try:
                self._run(job)
            except Exception as exc:
                log.exception("job %s failed", job_id)
                with self._lock:
                    for doc in job["docs"]:
                        if doc["status"] in ("queued", "running"):
                            doc["status"] = "paused"
                    self._update(job, status="failed", message=str(exc) or type(exc).__name__)

    def _pause(self, job: dict[str, Any]) -> None:
        with self._lock:
            self._stop.discard(job["id"])
            for doc in job["docs"]:
                if doc["status"] in ("queued", "running"):
                    doc["status"] = "paused"
            self._update(job, status="paused", message="")

    def _models(self, key: object, load: Callable[[], Any]) -> Any:
        """Keep the last used models in memory, one set at a time."""
        if self._cache is None or self._cache[0] != key:
            self._cache = None
            self._cache = (key, load())
        return self._cache[1]

    def _run(self, job: dict[str, Any]) -> None:
        settings = Settings(**job["settings"])
        self._update(job, status="running", message="loading_models")
        try:
            read = self._line_runner(settings) if settings.mode == "lines" else self._book_runner(settings)
        except Exception as exc:
            log.exception("models could not be loaded")
            raise RuntimeError(
                "The OCR models could not be loaded. They are downloaded once from huggingface.co, which needs an "
                f"internet connection; for offline use start with --model-dir. ({type(exc).__name__}: {exc})"
            ) from exc
        self._update(job, message="stopping" if job["id"] in self._stop else "")
        for k, doc in enumerate(job["docs"]):
            if doc["status"] == "complete":
                continue
            if job["id"] in self._stop:
                break
            self._update(job, doc, status="running", error="")
            try:
                read(job, k, doc)
            except Exception as exc:
                log.exception("document %s failed", doc["name"])
                self._update(job, doc, status="failed", error=str(exc) or type(exc).__name__)
        states = {d["status"] for d in job["docs"]}
        if states <= {"complete", "failed"}:
            self._stop.discard(job["id"])
            final = "complete" if "failed" not in states else "failed" if len(states) == 1 else "completed_with_errors"
            self._update(job, status=final, message="")
        else:
            self._pause(job)

    def _book_paths(self, settings: Settings) -> ModelPaths:
        """Complete local files are used as they are: asking the hub about each one takes minutes when offline."""
        local = model_files(settings, self.options)
        if all(local.values()):
            return ModelPaths(**local)  # type: ignore[arg-type]
        key = (settings.version, settings.english)
        if key not in self._paths:
            self._paths[key] = resolve_model_paths(
                version=settings.version,
                model_dir=self.options.model_dir,
                reader_path=self.options.model,
                layout_path=self.options.layout_model,
                english=settings.english,
            )
        return self._paths[key]

    def _book_runner(self, settings: Settings) -> Callable[[dict[str, Any], int, dict[str, Any]], None]:
        paths = self._book_paths(settings)
        models = None
        if settings.workers == 1:
            models = self._models(paths, lambda: load_models_from_paths(paths))
            engine.set_layout_threshold(models, settings.layout_threshold)

        def read(job: dict[str, Any], k: int, doc: dict[str, Any]) -> None:
            work = self.doc_dir(job["id"], k) / "work"
            inputs = [self.root / job["id"] / f for f in doc["files"]]
            tasks = engine.plan(inputs, settings.page_list(), work)
            pages = [{"id": t.page_id, "source": Path(t.path).name, "number": t.number} for t in tasks]
            saved = [t.page_id for t in tasks if engine.checkpoint(work, t.page_id).is_file()]
            self._update(job, doc, pages=pages, done=saved)

            def done(page_id: str) -> None:
                with self._lock:
                    doc["done"].append(page_id)
                    self._save(job)

            def stopping() -> bool:
                return job["id"] in self._stop

            todo = [t for t in tasks if t.page_id not in set(saved)]
            try:
                if models is not None:
                    engine.run_pages(todo, models, done=done, stopping=stopping)
                elif todo:
                    engine.run_pages_parallel(
                        todo, paths, settings.layout_threshold, settings.workers, done=done, stopping=stopping
                    )
            finally:
                finished = [p["id"] for p in pages if p["id"] in set(doc["done"])]
                if finished:  # also after a pause or an error, so finished pages can be downloaded
                    engine.assemble(
                        work,
                        self.doc_dir(job["id"], k) / "out",
                        finished,
                        doc["name"],
                        page_breaks=settings.page_breaks,
                        separator=settings.page_separator,
                    )
            self._update(job, doc, status="complete" if len(finished) == len(pages) else "paused")

        return read

    def _line_runner(self, settings: Settings) -> Callable[[dict[str, Any], int, dict[str, Any]], None]:
        def load() -> Waraqa:
            local = model_files(settings, self.options)
            custom = self.options.model or self.options.model_dir
            if local["reader"] and (local["lines"] or custom):
                return Waraqa(local["reader"], lines=local["lines"])
            if self.options.model:
                raise FileNotFoundError(self.options.model)
            return Waraqa.from_hub(settings.version)

        ocr = self._models(("lines", settings.version), load)

        def read(job: dict[str, Any], k: int, doc: dict[str, Any]) -> None:
            folder = self.doc_dir(job["id"], k)
            for name in ("work/previews", "work/pages", "out"):
                (folder / name).mkdir(parents=True, exist_ok=True)
            ids = [f"p{n:04d}" for n in range(1, len(doc["files"]) + 1)]
            self._update(
                job, doc, pages=[{"id": i, "source": Path(f).name, "number": None} for i, f in zip(ids, doc["files"])]
            )
            for page_id, file in zip(ids, doc["files"]):
                if page_id in doc["done"]:
                    continue
                if job["id"] in self._stop:
                    break
                path = self.root / job["id"] / file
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

        return read
