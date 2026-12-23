"""Projects: every PDF in a folder and its subfolders, read one by one into the same folder structure.

Each PDF is a job of its own, so a finished one can be reviewed, corrected and exported while others are being read.

A project lives in its output folder, so that folder can be moved or opened on another computer:

    waraqa-project.json        name, books, where the PDFs were
    .waraqa/jobs/<id>/         one book: pages, pictures, corrections
    .waraqa/originals/         copies of the PDFs, when asked for
    .waraqa/open.json          which computer has it open
    <folders of the input>/    the results

The app's own data only lists the projects this computer knows (``projects/<id>.json``).
"""

from __future__ import annotations

import contextlib
import itertools
import json
import logging
import os
import platform
import re
import shutil
import threading
import time
import uuid
from collections.abc import Iterable
from dataclasses import replace
from pathlib import Path, PurePosixPath
from typing import Any

from .jobs import (
    JOB_ID,
    RESUMABLE,
    BadRequest,
    JobStore,
    Settings,
    check_folder,
    folder_path,
    packed,
    unpacked,
    write_json,
)

log = logging.getLogger(__name__)
MAX_BOOKS = 5000
FORMAT = 1
LEGACY = ("id", "name", "created", "input_dir", "output_dir", "jobs")
PROJECT_FILE = "waraqa-project.json"
DATA = ".waraqa"
CHECK_EVERY = 20  # seconds between looks at the project folders
LOCK_AGE = 120  # an older sign of life is of an app that did not close properly


class Busy(Exception):
    """The project is open on another computer."""

    def __init__(self, host: str) -> None:
        super().__init__(f"this project is open on {host}")
        self.host = host


class Gone(BadRequest):
    """The folder of a project is not there now."""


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
        if here != root and PROJECT_FILE in names:  # results of another project
            folders.clear()
            continue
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
        self._away: dict[str, dict[str, Any]] = {}  # known projects that cannot be used now
        self._changes = threading.RLock()  # one project at a time is brought in or taken out
        self._closing = threading.Event()
        self._copier: threading.Thread | None = None
        self._watcher: threading.Thread | None = None
        machine = self.root.parent / "machine.json"
        try:
            self.machine = str(json.loads(machine.read_text(encoding="utf-8"))["id"])
        except (OSError, ValueError, KeyError, TypeError):
            self.machine = uuid.uuid4().hex
            write_json(machine, {"id": self.machine})
        for path in self.root.glob("*.json"):
            try:
                project = json.loads(path.read_text(encoding="utf-8"))
                if project["id"] != path.stem or not JOB_ID.fullmatch(path.stem):
                    continue
                if "jobs" in project:  # from before projects were kept in their output folder
                    self._projects[path.stem] = project | {"portable": False}
                    self.store.bases[path.stem] = [Path(project["input_dir"])]
                    self._count(self._projects[path.stem])
                else:
                    self._away[path.stem] = project | {"status": "missing", "host": ""}
            except (OSError, ValueError, KeyError, TypeError):
                log.warning("skipping unreadable project %s", path)
        for project_id in list(self._away):
            with contextlib.suppress(BadRequest, Busy, OSError):
                self._load(project_id)

    # ---------------------------------------------------------------- the folder of a project

    def start(self) -> None:
        self._watcher = threading.Thread(target=self._watch, name="waraqa-projects", daemon=True)
        self._watcher.start()
        self._copy_soon()

    def close(self) -> None:
        self._closing.set()
        for thread in (self._copier, self._watcher):
            if thread is not None:
                thread.join(timeout=3)
        for project in list(self._projects.values()):
            self._unlock(project)

    @staticmethod
    def _open_file(root: Path) -> Path:
        return root / DATA / "open.json"

    def _holder(self, root: Path) -> dict[str, Any] | None:
        """Who has the project open, or None."""
        try:
            lock = json.loads(self._open_file(root).read_text(encoding="utf-8"))
            return {"machine": str(lock["machine"]), "host": str(lock["host"]), "time": float(lock["time"])}
        except FileNotFoundError:
            return None

    def _lock(self, root: Path) -> None:
        host = platform.node() or "another computer"
        write_json(self._open_file(root), {"machine": self.machine, "host": host, "time": time.time()})

    def _unlock(self, project: dict[str, Any]) -> None:
        if project["portable"]:
            root = Path(project["output_dir"])
            with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
                if (holder := self._holder(root)) and holder["machine"] == self.machine:
                    self._open_file(root).unlink()

    def _remember(self, project: dict[str, Any]) -> None:
        kept = {k: project[k] for k in ("id", "name", "created", "input_dir", "output_dir")}
        write_json(self.root / f"{project['id']}.json", kept)

    @staticmethod
    def _write(project: dict[str, Any]) -> None:
        """The project file. Its place next to the PDFs is kept too, for when both folders move together."""
        root = Path(project["output_dir"])
        saved = {k: project[k] for k in ("id", "name", "created", "input_dir", "jobs", "copy_pdfs")}
        with contextlib.suppress(ValueError):  # another drive on Windows
            saved["input_relative"] = Path(os.path.relpath(project["input_dir"], root)).as_posix()
        write_json(root / PROJECT_FILE, {"waraqa_project": FORMAT} | saved)

    def _load(self, project_id: str) -> None:
        """Bring in a project this computer knows from its folder."""
        known = self._away[project_id]
        try:
            self._open_folder(Path(known["output_dir"]))
        except (BadRequest, OSError):
            known.update(status="missing", host="")
            raise

    def _open_folder(self, root: Path, *, force: bool = False) -> str:
        try:
            raw = json.loads((root / PROJECT_FILE).read_text(encoding="utf-8"))
            if not isinstance(raw, dict) or not isinstance(raw.get("waraqa_project"), int):
                raise ValueError("not a project")
            if raw["waraqa_project"] > FORMAT:
                raise BadRequest("this project was made by a newer version of the app; update the app to open it")
            project_id, ids = raw["id"], raw["jobs"]
            if not all(isinstance(i, str) and JOB_ID.fullmatch(i) for i in (project_id, *ids)):
                raise ValueError("bad id")
            project = {
                "id": project_id,
                "name": str(raw["name"]),
                "created": float(raw["created"]),
                "output_dir": str(root),
                "jobs": list(dict.fromkeys(ids)),
                "copy_pdfs": raw.get("copy_pdfs") is True,
                "portable": True,
            }
            places = [str(raw["input_dir"]), str(raw.get("input_relative") or "")]
        except FileNotFoundError as exc:
            raise Gone(f"there is no Waraqa project in this folder: {root}") from exc
        except (ValueError, KeyError, TypeError) as exc:
            if isinstance(exc, BadRequest):
                raise
            raise BadRequest(f"the project file cannot be read: {root / PROJECT_FILE}") from exc
        before = self._projects.get(project_id)
        if before is not None and before["portable"] and Path(before["output_dir"]) == root:
            return project_id
        holder = None
        with contextlib.suppress(ValueError, KeyError, TypeError):
            holder = self._holder(root)
        fresh = holder is not None and abs(time.time() - holder["time"]) < LOCK_AGE
        if holder and fresh and holder["machine"] != self.machine and not force:
            if project_id in self._away:
                self._away[project_id] |= {"status": "busy", "host": holder["host"]}
            raise Busy(holder["host"])
        if before is not None:
            self._unload(before)
        self._lock(root)
        known = self._away.get(project_id) or before
        candidates = [Path(known["input_dir"])] if known else []
        candidates += [Path(os.path.normpath(root / places[1]))] if places[1] else []
        candidates += [Path(places[0])]
        books = []
        for job_id in project["jobs"]:
            folder = root / DATA / "jobs" / job_id
            try:
                job = unpacked(json.loads((folder / "job.json").read_text(encoding="utf-8")), root, project_id)
                if job["id"] != job_id:
                    raise ValueError("bad id")
                books.append((job, folder))
            except (OSError, ValueError, KeyError, TypeError) as exc:
                log.warning("skipping book %s of %s: %s", job_id, root, exc)
        if not books:
            raise BadRequest(f"no book of this project can be read: {root}. Was the folder copied completely?")
        paths = [job["path"] for job, _ in books]
        found = next((c for c in candidates if any((c / p).is_file() for p in paths)), candidates[0])
        project["input_dir"] = str(found)
        for job, folder in books:
            self.store.adopt(job, folder)
        self.store.bases[project_id] = [root / DATA / "originals", found]
        self._remember(project)
        self._count(project)
        self._projects[project_id] = project
        self._away.pop(project_id, None)
        self._copy_soon()
        return project_id

    def _unload(self, project: dict[str, Any], status: str = "missing", host: str = "") -> None:
        self.store.release(project["jobs"])
        self._projects.pop(project["id"], None)
        self._away[project["id"]] = {k: project[k] for k in ("id", "name", "created", "input_dir", "output_dir")} | {
            "status": status,
            "host": host,
        }

    def _count(self, project: dict[str, Any]) -> None:
        project["missing"] = self.store.missing_inputs(project["jobs"])
        if project["portable"]:
            copies = Path(project["output_dir"]) / DATA / "originals"
            paths = self.store.paths(project["jobs"])
            project["copied"] = sum((copies / p).is_file() for p in paths) if project["copy_pdfs"] else 0

    def _watch(self) -> None:
        while not self._closing.wait(CHECK_EVERY):
            try:
                self.check()
            except Exception:
                log.exception("the project folders could not be checked")

    def check(self) -> None:
        """Notice folders that went away or came back, and projects taken over by another computer."""
        with self._changes:
            self._check()
        self._copy_soon()

    def _check(self) -> None:
        for project in list(self._projects.values()):
            if project["portable"]:
                root = Path(project["output_dir"])
                if not (root / PROJECT_FILE).is_file():
                    self._unload(project)
                    continue
                try:
                    holder = self._holder(root)
                    if holder is None or holder["machine"] != self.machine:
                        # Used elsewhere since, so what is in memory is out of date.
                        self._unload(project, "busy", holder["host"] if holder else "")
                        continue
                    self._lock(root)
                except (OSError, ValueError, KeyError, TypeError):
                    log.warning("%s could not be updated", self._open_file(root))
            self._count(project)
        for project_id in list(self._away):
            with contextlib.suppress(BadRequest, Busy, OSError):
                self._load(project_id)

    # ---------------------------------------------------------------- copies of the PDFs

    def _copy_soon(self) -> None:
        if self._watcher is None or (self._copier is not None and self._copier.is_alive()):
            return
        self._copier = threading.Thread(target=self._copy_all, name="waraqa-copies", daemon=True)
        self._copier.start()

    def _copy_all(self) -> None:
        for project in list(self._projects.values()):
            if not project["portable"] or not project["copy_pdfs"]:
                continue
            root = Path(project["output_dir"])
            try:
                for path in self.store.paths(project["jobs"]):
                    source, target = Path(project["input_dir"]) / path, root / DATA / "originals" / path
                    if target.is_file() or not source.is_file():
                        continue
                    if not self._copy(project, source, target):
                        return
                    project["copied"] += 1
                project["copy_error"] = ""
            except OSError as exc:
                log.exception("the PDFs of %s could not be copied", root)
                project["copy_error"] = f"The PDFs could not all be copied ({exc.strerror or type(exc).__name__})."

    def _copy(self, project: dict[str, Any], source: Path, target: Path) -> bool:
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_name(target.name + ".part")
        try:
            with source.open("rb") as read, partial.open("wb") as write:
                while chunk := read.read(1 << 22):
                    if self._closing.is_set() or self._projects.get(project["id"]) is not project:
                        return False
                    write.write(chunk)
            os.replace(partial, target)
            return True
        finally:
            partial.unlink(missing_ok=True)

    @staticmethod
    def _check_space(root: Path, needed: int) -> None:
        if (free := shutil.disk_usage(root).free) < needed:
            raise BadRequest(
                f"there is not enough space in {root} for copies of the PDFs: "
                f"{needed / 1e9:.1f} GB needed, {free / 1e9:.1f} GB free"
            )

    def copy_pdfs(self, project_id: str) -> dict[str, Any]:
        """Add the PDFs to the project, so another computer needs nothing but its folder."""
        project = self._get(project_id)
        if not project["portable"]:
            raise BadRequest("make the project portable first")
        root = Path(project["output_dir"])
        sizes = 0
        for path in self.store.paths(project["jobs"]):
            with contextlib.suppress(OSError):
                sizes += (Path(project["input_dir"]) / path).stat().st_size
        self._check_space(root, sizes)
        project["copy_pdfs"] = True
        self._write(project)
        self._count(project)
        self._copy_soon()
        return self.snapshot(project_id)

    # ---------------------------------------------------------------- new projects

    def _find(self, root: Path, *more: Path) -> tuple[list[tuple[str, int]], list[str]]:
        # Results can be inside the folder; their searchable PDFs are not new books.
        skip = {self.store.root.parent, *more, *(Path(p["output_dir"]) for p in self._known())}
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
        if (root / PROJECT_FILE).is_file():
            raise BadRequest("this folder is a Waraqa project; use Open project")
        books, unreadable = self._find(root)
        return {
            "input_dir": str(root),
            "output_dir": self._suggest_output(root),
            "books": [{"path": path, "size": size} for path, size in books],
            "unreadable": unreadable,
        }

    def create(self, raw: object) -> dict[str, Any]:
        if not isinstance(raw, dict) or not {"input_dir"} <= set(raw) <= {
            "input_dir",
            "output_dir",
            "settings",
            "copy_pdfs",
        }:
            raise BadRequest("expected input_dir, output_dir, settings and copy_pdfs")
        if not isinstance(raw.get("copy_pdfs", False), bool):
            raise BadRequest("invalid copy_pdfs")
        settings = Settings.parse(raw.get("settings", {}))
        if settings.mode != "book":
            raise BadRequest("folders are read in book mode only")
        settings = replace(settings, pages="", title="", combine=False)  # these are about one document
        root = self._input(raw)
        output = folder_path(raw.get("output_dir", ""), "output_dir") or Path(self._suggest_output(root))
        if output == root:
            raise BadRequest("the results need a folder of their own, not the one with the PDFs")
        if (output / PROJECT_FILE).exists():
            raise BadRequest("the folder for the results already holds a project; open it, or choose another folder")
        books, _ = self._find(root, output)
        if not books:
            raise BadRequest("there are no PDFs in this folder or its subfolders")
        check_folder(output, create=True)
        if raw.get("copy_pdfs"):
            self._check_space(output, sum(size for _, size in books))
        project_id = uuid.uuid4().hex
        jobs = [uuid.uuid4().hex for _ in books]
        project = {
            "id": project_id,
            "name": root.name or str(root),
            "created": time.time(),
            "input_dir": str(root),
            "output_dir": str(output),
            "jobs": jobs,
            "portable": True,
            "copy_pdfs": raw.get("copy_pdfs", False),
            "copied": 0,
            "missing": 0,
        }
        data = output / DATA / "jobs"
        try:
            data.mkdir(parents=True, exist_ok=True)
            self.store.bases[project_id] = [output / DATA / "originals", root]
            for job_id, (path, size) in zip(jobs, books):
                self.store.add(
                    job_id,
                    [(Path(path).stem, [path])],  # read where it is, not copied
                    settings,
                    folder=data / job_id,
                    project=project_id,
                    path=path,
                    size=size,
                    portable=str(output),
                    output_dir=str(output / PurePosixPath(path).parent),
                    reviewed=False,
                )
            self._lock(output)
            self._write(project)  # last: with this file, it is a project
            self._remember(project)
        except OSError as exc:
            self.store.release(jobs)
            for job_id in jobs:
                shutil.rmtree(data / job_id, ignore_errors=True)
            (output / PROJECT_FILE).unlink(missing_ok=True)
            raise BadRequest(f"the project cannot be saved in {output} ({exc.strerror})") from exc
        self._projects[project_id] = project
        self.store.enqueue(jobs)
        self._copy_soon()
        return self.snapshot(project_id)

    # ---------------------------------------------------------------- projects made elsewhere or earlier

    def open(self, raw: object) -> dict[str, Any]:
        """Open the project in a folder. ``force`` takes it over from another computer, which then lets go of it."""
        if not isinstance(raw, dict) or not {"output_dir"} <= set(raw) <= {"output_dir", "force"}:
            raise BadRequest("expected output_dir and force")
        root = folder_path(raw["output_dir"], "output_dir")
        if root is None:
            raise BadRequest("choose the folder of the project")
        if root.name in (PROJECT_FILE, DATA):
            root = root.parent
        check_folder(root, create=False)
        if not (root / PROJECT_FILE).is_file():
            raise BadRequest(f"there is no Waraqa project in this folder: {root}")
        if not os.access(root, os.W_OK):
            raise BadRequest(f"files cannot be saved in this folder: {root}")
        with self._changes:
            return self.snapshot(self._open_folder(root, force=raw.get("force") is True))

    def find_originals(self, project_id: str, raw: object) -> dict[str, Any]:
        """Say where the PDFs of a project are on this computer."""
        project = self._get(project_id)
        root = self._input(raw if isinstance(raw, dict) else {})
        before = self.store.bases[project_id]
        self.store.bases[project_id] = [*before[:-1], root]
        if self.store.missing_inputs(project["jobs"]) >= project["missing"]:
            self.store.bases[project_id] = before
            raise BadRequest(f"the missing PDFs are not in this folder, or they are not the same files: {root}")
        project["input_dir"] = str(root)
        if project["portable"]:
            self._remember(project)
        else:
            write_json(self.root / f"{project_id}.json", {k: v for k, v in project.items() if k in LEGACY})
        self._count(project)
        self._copy_soon()
        return self.snapshot(project_id)

    def make_portable(self, project_id: str) -> dict[str, Any]:
        """Move a project from the app's own data into its output folder."""
        project = self._get(project_id)
        root = Path(project["output_dir"])
        if project["portable"]:
            return self.snapshot(project_id)
        check_folder(root, create=True)
        if (root / PROJECT_FILE).exists():
            raise BadRequest("the output folder already holds another project")
        data = root / DATA / "jobs"
        with self._changes, self.store.locked():  # nothing may change while it is copied
            if self.store.busy(project["jobs"]):
                raise BadRequest("pause the project first")
            moved = project | {"portable": True, "copy_pdfs": False}
            old, books = {}, []
            try:
                for job_id, job in self.store.raw(project["jobs"]):
                    old[job_id] = self.store.job_dir(job_id)
                    published = job["docs"][0].get("folder")
                    if published and not Path(published).is_relative_to(root):
                        job["docs"][0]["folder"] = ""
                    shutil.rmtree(data / job_id, ignore_errors=True)
                    keep = shutil.ignore_patterns("searchable.pdf") if job["docs"][0].get("folder") else None
                    shutil.copytree(old[job_id], data / job_id, ignore=keep)
                    source = Path(project["input_dir"]) / job["path"]
                    size = {"size": source.stat().st_size} if source.is_file() else {}
                    job |= {"portable": str(root), **size}
                    write_json(data / job_id / "job.json", packed(job))
                    books.append(unpacked(json.loads(json.dumps(packed(job))), root, project_id))
                self._lock(root)
                self._write(moved)
            except OSError as exc:
                shutil.rmtree(root / DATA, ignore_errors=True)
                raise BadRequest(f"the project cannot be saved in {root} ({exc.strerror})") from exc
            self._remember(moved)
            self.store.release(list(old))
            for job in books:
                self.store.adopt(job, data / job["id"])
            self.store.bases[project_id] = [root / DATA / "originals", Path(project["input_dir"])]
            self._count(moved)
            self._projects[project_id] = moved
        for folder in old.values():
            shutil.rmtree(folder, ignore_errors=True)
        return self.snapshot(project_id)

    # ---------------------------------------------------------------- requests

    def list(self) -> list[dict[str, Any]]:
        found = [{k: v for k, v in self.snapshot(i).items() if k != "books"} for i in list(self._projects)]
        return sorted([*found, *self._away.values()], key=lambda p: -p["created"])

    def _known(self) -> list[dict[str, Any]]:
        return [*self._projects.values(), *self._away.values()]

    def _get(self, project_id: str) -> dict[str, Any]:
        """A project that can be used now; one that was away is looked for again."""
        if project_id not in self._projects and project_id in self._away:
            with self._changes:
                if project_id in self._away:
                    self._load(project_id)
        return self._projects[project_id]

    def snapshot(self, project_id: str) -> dict[str, Any]:
        full = self._get(project_id)
        project = {k: v for k, v in full.items() if k != "jobs"}
        books = self.store.books(full["jobs"])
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
        books = self.store.books(self._get(project_id)["jobs"])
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
        for job_id in self._get(project_id)["jobs"]:
            with contextlib.suppress(KeyError):
                self.store.set_export(job_id, raw)
        return self.snapshot(project_id)

    def delete(self, project_id: str) -> None:
        """Forget a project. The PDFs and its output folder stay, and with it the project can be opened again."""
        if project_id in self._away:
            (self.root / f"{project_id}.json").unlink(missing_ok=True)
            del self._away[project_id]
            return
        project = self._projects[project_id]
        if self._jobs(project_id, ("queued", "running")):
            raise BadRequest("pause the project before deleting it")
        if project["portable"]:
            self.store.release(project["jobs"])
            self._unlock(project)
        else:
            for job_id in project["jobs"]:
                with contextlib.suppress(KeyError):
                    self.store.delete(job_id)
        (self.root / f"{project_id}.json").unlink(missing_ok=True)
        del self._projects[project_id]
