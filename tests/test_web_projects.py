"""Projects: a folder of PDFs read one by one into the same folder structure, and reviewed afterwards."""

from __future__ import annotations

import json
import threading

import pytest

pytest.importorskip("starlette")
from test_web import Lines, client, encoded, wait  # noqa: F401

from waraqa.web import jobs
from waraqa.web.projects import Projects

EXPORTS = {"-searchable.pdf", ".epub", ".docx", ".md", ".html", ".txt", ".jsonl"}


@pytest.fixture
def library(tmp_path):
    root = tmp_path / "مكتبة"
    for name in ("فقه/جزء 10/ب.pdf", "فقه/جزء 2/ب.pdf", "فقه/أصول.PDF", "أ.pdf", ".hidden/x.pdf", "._أ.pdf"):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(encoded("PDF"))
    (root / "فقه" / "ملاحظات.txt").write_text("x")
    return root


ORDER = ["أ.pdf", "فقه/أصول.PDF", "فقه/جزء 2/ب.pdf", "فقه/جزء 10/ب.pdf"]


def create(client, library, output, **settings):  # noqa: F811
    body = {"input_dir": str(library), "output_dir": str(output), "settings": settings}
    response = client.post("/api/projects", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def settled(client, project_id, test=lambda p: p["status"] not in ("queued", "running")):  # noqa: F811
    done = threading.Event()
    for _ in range(400):
        project = client.get(f"/api/projects/{project_id}").json()
        if test(project):
            return project
        done.wait(0.05)
    raise AssertionError(project)


def test_results_repeat_the_folders_of_the_input(client, library, tmp_path):  # noqa: F811
    found = client.post("/api/projects/scan", json={"input_dir": str(library)}).json()
    assert [b["path"] for b in found["books"]] == ORDER
    assert found["output_dir"] == str(tmp_path / "مكتبة - OCR")
    before = {p: p.read_bytes() for p in library.rglob("*") if p.is_file()}

    output = tmp_path / "out"
    project = settled(client, create(client, library, output, pages="9", title="x", combine=True)["id"])
    assert (project["status"], project["finished"], project["total"]) == ("complete", 4, 4)
    assert [b["path"] for b in project["books"]] == ORDER
    for path in ORDER:
        folder = (output / path).with_suffix("")
        stem = folder.name
        assert {stem + s for s in EXPORTS} <= {p.name for p in folder.iterdir()}
    assert {p: p.read_bytes() for p in library.rglob("*") if p.is_file()} == before
    assert not list((tmp_path / "jobs").glob("*/input")), "PDFs are read where they are"

    listed = client.get("/api/projects").json()
    assert [p["id"] for p in listed] == [project["id"]] and "books" not in listed[0]
    assert client.get("/api/jobs").json() == []  # the books are shown in the project, not as separate runs
    assert Projects(jobs.JobStore(tmp_path)).snapshot(project["id"])["books"] == project["books"]

    assert client.delete(f"/api/projects/{project['id']}").status_code == 204
    assert client.get(f"/api/projects/{project['id']}").status_code == 404
    assert (output / "أ" / "أ.epub").is_file() and not list((tmp_path / "jobs").iterdir())


def test_a_finished_book_is_corrected_while_others_are_read(client, library, tmp_path):  # noqa: F811
    Lines.gate = threading.Event()
    (library / "فقه" / "أصول.PDF").write_bytes(encoded("PDF", 2))
    project = create(client, library, tmp_path / "out")
    first = settled(client, project["id"], lambda p: p["finished"] == 1)["books"][0]["job"]
    page = f"/api/jobs/{first}/docs/0/pages/p0001/roles"
    assert client.patch(page, json={"0": "heading"}).status_code == 204
    assert client.get(f"/api/projects/{project['id']}").json()["books"][0]["edited"]
    assert client.patch(f"/api/jobs/{first}", json={"reviewed": True}).status_code == 200
    Lines.gate.set()
    # The corrected file is ready before the queue is empty.
    order = []
    attempt = client.app.state.store._attempt
    client.app.state.store._attempt = lambda job_id: (order.append(job_id), attempt(job_id))
    project = settled(client, project["id"])
    book = project["books"][0]
    assert book["reviewed"] and not book["edited"] and project["reviewed"] == 1
    assert order[0] == first
    assert "# " in (tmp_path / "out" / "أ" / "أ.md").read_text(encoding="utf-8")
    assert client.patch(f"/api/jobs/{first}", json={"reviewed": "yes"}).status_code == 400


def test_pause_resume_and_a_damaged_pdf(client, library, tmp_path):  # noqa: F811
    Lines.gate = threading.Event()
    (library / "فقه" / "جزء 2" / "ب.pdf").write_bytes(b"not a PDF")
    project_id = create(client, library, tmp_path / "out")["id"]
    settled(client, project_id, lambda p: p["books"][1]["status"] == "running")
    assert client.delete(f"/api/projects/{project_id}").status_code == 400
    paused = client.post(f"/api/projects/{project_id}/stop").json()
    assert [b["status"] for b in paused["books"][2:]] == ["paused", "paused"]
    Lines.gate.set()
    paused = settled(client, project_id)
    assert paused["status"] == "paused"

    client.post(f"/api/projects/{project_id}/resume")
    project = settled(client, project_id)
    assert (project["status"], project["finished"]) == ("completed_with_errors", 3)
    assert "damaged" in project["books"][2]["error"]
    (library / "فقه" / "جزء 2" / "ب.pdf").write_bytes(encoded("PDF"))
    calls = Lines.calls
    client.post(f"/api/projects/{project_id}/resume")
    assert settled(client, project_id)["status"] == "complete"
    assert Lines.calls == calls + 1  # only the repaired one
    assert client.post(f"/api/projects/{project_id}/resume").status_code == 400


def test_export_choices_for_every_book(client, library, tmp_path):  # noqa: F811
    Lines.gate = threading.Event()
    project_id = create(client, library, tmp_path / "out")["id"]
    settled(client, project_id, lambda p: p["finished"] == 1)
    assert client.post(f"/api/projects/{project_id}/export", json={"pages": "1"}).status_code == 400
    assert client.post(f"/api/projects/{project_id}/export", json={"page_separator": "=={page}=="}).status_code == 200
    Lines.gate.set()
    settled(client, project_id)
    texts = [p.read_text(encoding="utf-8") for p in (tmp_path / "out").rglob("*.txt")]
    assert len(texts) == 4 and all("==1==" in text for text in texts)


def test_missing_models_stop_the_project_once(client, library, tmp_path, monkeypatch):  # noqa: F811
    tried = []

    def load(_paths):
        tried.append(1)
        raise OSError("offline")

    monkeypatch.setattr(jobs, "load_models_from_paths", load)
    project = settled(client, create(client, library, tmp_path / "out")["id"])
    assert [b["status"] for b in project["books"]] == ["failed", "paused", "paused", "paused"] and len(tried) == 1
    assert "offline" in project["books"][0]["error"]


def test_nothing_is_overwritten_and_results_are_not_read_as_input(client, library, tmp_path):  # noqa: F811
    (library / "فقه.pdf").write_bytes(encoded("PDF"))  # a PDF named like the folder next to it
    output = library / "النتائج"
    (output / "أ").mkdir(parents=True)
    (output / "أ" / "أ.md").write_text("mine")
    project = settled(client, create(client, library, output)["id"])
    folders = {b["path"]: b["folder"] for b in project["books"]}
    assert folders["أ.pdf"] == str(output / "أ (2)") and (output / "أ" / "أ.md").read_text() == "mine"
    assert folders["فقه.pdf"] == str(output / "فقه")
    assert folders["فقه/أصول.PDF"] == str(output / "فقه" / "أصول")

    (output / "أ" / "copy.pdf").write_bytes(encoded("PDF"))
    again = client.post("/api/projects/scan", json={"input_dir": str(library)}).json()
    assert len(again["books"]) == 5

    # Moved PDFs give a clear message, and updating reuses the same folder.
    first = project["books"][0]["job"]
    client.post(f"/api/jobs/{first}/export", json={"page_breaks": True})
    assert wait(client, first)["docs"][0]["folder"] == folders[project["books"][0]["path"]]
    (library / project["books"][0]["path"]).rename(tmp_path / "moved.pdf")
    client.post(f"/api/jobs/{first}/export", json={})
    failed = wait(client, first)
    assert failed["status"] == "failed" and "moved or deleted" in failed["docs"][0]["error"]


def test_bad_project_requests(client, library, tmp_path):  # noqa: F811
    def status(**body):
        return client.post("/api/projects", json=body).status_code

    (tmp_path / "empty").mkdir()
    assert status(input_dir="") == status(input_dir="relative") == status(input_dir=str(tmp_path / "none")) == 400
    assert status(input_dir=str(tmp_path / "empty")) == status(input_dir=str(library), output_dir=str(library)) == 400
    assert status(input_dir=str(library), settings={"mode": "lines"}) == status(input_dir=str(library), x=1) == 400
    assert client.get("/api/projects").json() == [] and not (tmp_path / "مكتبة - OCR").exists()
    client.app.state.folders_editable = False
    assert status(input_dir=str(library)) == 403
    assert client.post("/api/projects/scan", json={"input_dir": "/"}).status_code == 403


def test_projects_survive_a_restart(client, library, tmp_path):  # noqa: F811
    project_id = create(client, library, tmp_path / "out")["id"]
    last = settled(client, project_id)["books"][-1]["job"]
    path = tmp_path / "jobs" / last / "job.json"
    saved = json.loads(path.read_text(encoding="utf-8"))
    saved["status"] = saved["docs"][0]["status"] = "running"
    path.write_text(json.dumps(saved), encoding="utf-8")
    project = Projects(jobs.JobStore(tmp_path)).snapshot(project_id)
    assert (project["status"], project["finished"]) == ("paused", 3)
