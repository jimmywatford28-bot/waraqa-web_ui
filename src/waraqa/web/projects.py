"""Projects: every PDF in a folder and its subfolders, read one by one into the same folder structure.

Each PDF is a job of its own, so a finished one can be reviewed, corrected and exported while others are being read.
"""

from __future__ import annotations

import contextlib
import itertools
import json
import logging
import os
import re
import time
import uuid
from collections.abc import Iterable
from dataclasses import replace
from pathlib import Path, PurePosixPath
from typing import Any

from .jobs import JOB_ID, RESUMABLE, BadRequest, JobStore, Settings, check_folder, folder_path

log = logging.getLogger(__name__)
MAX_BOOKS = 5000


def _natural(name: str) -> list[str | int]:
    """Sort key that puts "Volume 2" before "Volume 10"."""
    return [int(part) if k % 2 else part for k, part in enumerate(re.split(r"(\d+)", name.casefold()))]


def _tree_order(path: str) -> list[tuple[int, list[str | int], str]]:
    """Sort key: the files of a folder, then its subfolders."""
    *folders, name = path.split("/")
    return [*((1, _natural(f), f) for f in folders), (0, _natural(name), name)]


def find_pdfs(root: Path, skip: Iterable[Path] = ()) -> tuple[list[tuple[str, int]], list[str]]:
    """(path below ``root``, size) of every PDF, and what could not be read. Hidden files and links to folders are
    ignored, and so are the folders in ``skip``."""
    left_out = set(skip)
    found: list[tuple[str, int]] = []
    unreadable: list[str] = []

    def failed(error: OSError) -> None:
        unreadable.append(os.fsencode(error.filename or root).decode("utf-8", "replace"))

    for folder, folders, names in os.walk(root, onerror=failed):
        here = Path(folder)
        folders[:] = [f for f in folders if not f.startswith(".") and here / f not in left_out]
        for name in names:
            if name.startswith(".") or not name.lower().endswith(".pdf"):
                continue
            path = here / name
            try:
                relative = path.relative_to(root).as_posix()
                relative.encode("utf-8")
                if path.is_file():
                    found.append((relative, path.stat().st_size))
            except (OSError, UnicodeEncodeError):
                unreadable.append(os.fsencode(path).decode("utf-8", "replace"))
            if len(found) > MAX_BOOKS:
                raise BadRequest(f"this folder has more than {MAX_BOOKS} PDFs; choose one of its subfolders")
    return sorted(found, key=lambda item: _tree_order(item[0])), unreadable


class Projects:
    def __init__(self, store: JobStore) -> None:
        self.store = store
        self.root = store.root.parent / "projects"
        self.root.mkdir(parents=True, exist_ok=True)
        self._projects: dict[str, dict[str, Any]] = {}
        for path in self.root.glob("*.json"):
            try:
                project = json.loads(path.read_text(encoding="utf-8"))
                if project["id"] == path.stem and JOB_ID.fullmatch(path.stem):
                    self._projects[path.stem] = project
            except (OSError, ValueError, KeyError, TypeError):
                log.warning("skipping unreadable project %s", path)

    # ---------------------------------------------------------------- new projects

    def _find(self, root: Path, *more: Path) -> tuple[list[tuple[str, int]], list[str]]:
        # Results can be inside the folder; their searchable PDFs are not new books.
        skip = {self.store.root.parent, *more, *(Path(p["output_dir"]) for p in list(self._projects.values()))}
        if self.store.output_dir:
            skip.add(self.store.output_dir)
        return find_pdfs(root, skip)

    def _suggest_output(self, root: Path) -> str:
        """A folder that is not used yet: in the chosen output folder, or next to the input."""
        name = root.name or "Waraqa"
        base = self.store.output_dir / name if self.store.output_dir else root.with_name(f"{name} - OCR")
        for n in itertools.count(1):
            path = base if n == 1 else base.with_name(f"{base.name} ({n})")
            with contextlib.suppress(OSError):
                if path == root or (path.exists() and not (path.is_dir() and not any(path.iterdir()))):
                    continue
            return str(path)
        raise AssertionError

    def _input(self, raw: dict[str, Any]) -> Path:
        path = folder_path(raw.get("input_dir"), "input_dir")
        if path is None:
            raise BadRequest("choose the folder that holds the PDFs")
        check_folder(path, create=False)
        return path

    def scan(self, raw: object) -> dict[str, Any]:
        if not isinstance(raw, dict) or set(raw) != {"input_dir"}:
            raise BadRequest("expected input_dir")
        root = self._input(raw)
        books, unreadable = self._find(root)
        return {
            "input_dir": str(root),
            "output_dir": self._suggest_output(root),
            "books": [{"path": path, "size": size} for path, size in books],
            "unreadable": unreadable,
        }

    def create(self, raw: object) -> dict[str, Any]:
        if not isinstance(raw, dict) or not {"input_dir"} <= set(raw) <= {"input_dir", "output_dir", "settings"}:
            raise BadRequest("expected input_dir, output_dir and settings")
        settings = Settings.parse(raw.get("settings", {}))
        if settings.mode != "book":
            raise BadRequest("folders are read in book mode only")
        settings = replace(settings, pages="", title="", combine=False)  # these are about one document
        root = self._input(raw)
        output = folder_path(raw.get("output_dir", ""), "output_dir") or Path(self._suggest_output(root))
        if output == root:
            raise BadRequest("the results need a folder of their own, not the one with the PDFs")
        books, _ = self._find(root, output)
        if not books:
            raise BadRequest("there are no PDFs in this folder or its subfolders")
        check_folder(output, create=True)
        project_id = uuid.uuid4().hex
        jobs = [uuid.uuid4().hex for _ in books]
        project = {
            "id": project_id,
            "name": root.name or str(root),
            "created": time.time(),
            "input_dir": str(root),
            "output_dir": str(output),
            "jobs": jobs,
        }
        for job_id, (path, _size) in zip(jobs, books):
            self.store.add(
                job_id,
                [(Path(path).stem, [str(root / path)])],  # read where it is, not copied
                settings,
                project=project_id,
                path=path,
                output_dir=str(output / PurePosixPath(path).parent),
                reviewed=False,
            )
        partial = self.root / f"{project_id}.tmp"
        partial.write_text(json.dumps(project, ensure_ascii=False), encoding="utf-8")
        os.replace(partial, self.root / f"{project_id}.json")
        self._projects[project_id] = project
        self.store.enqueue(jobs)
        return self.snapshot(project_id)

    # ---------------------------------------------------------------- requests

    def list(self) -> list[dict[str, Any]]:
        projects = sorted(list(self._projects.values()), key=lambda p: -p["created"])
        return [{k: v for k, v in self.snapshot(p["id"]).items() if k != "books"} for p in projects]

    def snapshot(self, project_id: str) -> dict[str, Any]:
        project = {k: v for k, v in self._projects[project_id].items() if k != "jobs"}
        books = self.store.books(self._projects[project_id]["jobs"])
        states = {b["status"] for b in books}
        if states & {"queued", "running"}:
            status = "running" if "running" in states else "queued"
        elif "paused" in states:
            status = "paused"
        elif "failed" in states:
            status = "failed" if states == {"failed"} else "completed_with_errors"
        else:
            status = "complete"
        return project | {
            "status": status,
            "finished": sum(b["status"] == "complete" for b in books),
            "reviewed": sum(b["reviewed"] for b in books),
            "total": len(books),
            "books": books,
        }

    def _jobs(self, project_id: str, states: Iterable[str]) -> list[str]:
        """Jobs in one of these states, in order; a finished book whose files are being updated counts as complete."""
        books = self.store.books(self._projects[project_id]["jobs"])
        return [b["job"] for b in books if b["status"] in states]

    def stop(self, project_id: str) -> dict[str, Any]:
        # The last book first: otherwise the next one would start as soon as the current one stops.
        for job_id in reversed(self._jobs(project_id, ("queued", "running"))):
            self.store.stop(job_id)
        return self.snapshot(project_id)

    def resume(self, project_id: str) -> dict[str, Any]:
        jobs = self._jobs(project_id, RESUMABLE)
        if not jobs:
            raise BadRequest("there is nothing to resume")
        for job_id in jobs:
            self.store.resume(job_id)
        return self.snapshot(project_id)

    def export(self, project_id: str, raw: object) -> dict[str, Any]:
        """The same export settings for every book, read or not."""
        self.store.check_export(raw)
        for job_id in self._projects[project_id]["jobs"]:
            with contextlib.suppress(KeyError):
                self.store.set_export(job_id, raw)
        return self.snapshot(project_id)

    def delete(self, project_id: str) -> None:
        """Forget a project. The PDFs and the files in its output folder stay."""
        project = self._projects[project_id]
        if self._jobs(project_id, ("queued", "running")):
            raise BadRequest("pause the project before deleting it")
        for job_id in project["jobs"]:
            with contextlib.suppress(KeyError):
                self.store.delete(job_id)
        (self.root / f"{project_id}.json").unlink(missing_ok=True)
        del self._projects[project_id]
