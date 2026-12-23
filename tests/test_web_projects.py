"""Projects: a folder of PDFs read one by one into the same folder structure, and reviewed afterwards."""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import threading
import time
import zipfile

import pytest

pytest.importorskip("starlette")
from starlette.testclient import TestClient
from test_web import Lines, client, encoded, wait  # noqa: F401

from waraqa.web import jobs
from waraqa.web.app import create_app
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
    assert (output / "أ" / "أ.epub").is_file() and (output / "waraqa-project.json").is_file()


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
    texts = [p.read_text(encoding="utf-8") for p in (tmp_path / "out").rglob("*.txt") if ".waraqa" not in p.parts]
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

    # Updating reuses the same folder, and works without the PDF, except for the searchable one.
    first = project["books"][0]["job"]
    client.post(f"/api/jobs/{first}/export", json={"page_breaks": True})
    assert wait(client, first)["docs"][0]["folder"] == folders[project["books"][0]["path"]]
    (library / project["books"][0]["path"]).rename(tmp_path / "moved.pdf")
    client.post(f"/api/jobs/{first}/export", json={"exclude_footnotes": True})
    job = wait(client, first)
    assert job["status"] == "complete" and "searchable.pdf" in [f["name"] for f in job["docs"][0]["files"]]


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
    path = tmp_path / "out" / ".waraqa" / "jobs" / last / "job.json"
    saved = json.loads(path.read_text(encoding="utf-8"))
    saved["status"] = saved["docs"][0]["status"] = "running"
    path.write_text(json.dumps(saved), encoding="utf-8")
    project = Projects(jobs.JobStore(tmp_path)).snapshot(project_id)
    assert (project["status"], project["finished"]) == ("paused", 3)


@contextlib.contextmanager
def other_computer(tmp_path, name="other"):
    """The app with its own data, as on another machine."""
    with TestClient(create_app(jobs.JobStore(tmp_path / name)), base_url="http://127.0.0.1") as c:
        yield c


def open_folder(client, folder, **more):  # noqa: F811
    return client.post("/api/projects/open", json={"output_dir": str(folder), **more})


def test_project_folder_continues_on_another_computer(client, library, tmp_path):  # noqa: F811
    output = tmp_path / "out"
    made = settled(client, create(client, library, output)["id"])
    first, second = (b["job"] for b in made["books"][:2])
    client.patch(f"/api/jobs/{first}/docs/0/pages/p0001/roles", json={"0": "heading"})
    client.patch(f"/api/jobs/{first}", json={"reviewed": True})
    settled(client, made["id"], lambda p: not p["books"][0]["edited"])
    wait(client, first)
    for path in (output / ".waraqa").rglob("job.json"):
        assert str(tmp_path) not in path.read_text(encoding="utf-8")

    usb = tmp_path / "usb" / "نتائج"
    shutil.copytree(output, usb)
    library.rename(tmp_path / "not here")
    with other_computer(tmp_path) as there:
        assert open_folder(there, usb).status_code == 409  # the copy says that it is open here
        project = open_folder(there, usb / "waraqa-project.json", force=True).json()
        assert (project["finished"], project["reviewed"], project["missing"]) == (4, 1, 4)
        assert [b["path"] for b in project["books"]] == ORDER
        page = f"/api/jobs/{first}/docs/0/pages/p0001"
        assert there.get(f"{page}.json").json()["lines"][0]["role"] == "heading"
        assert there.get(f"{page}.jpg").status_code == 200

        # Corrections and exports need no PDF, and go into this copy.
        calls = Lines.calls
        there.patch(f"/api/jobs/{second}/docs/0/pages/p0001/roles", json={"0": "heading"})
        there.patch(f"/api/jobs/{second}", json={"reviewed": True})
        job = wait(there, second)
        assert job["status"] == "complete" and Lines.calls == calls
        assert "# " in (usb / "فقه" / "أصول" / "أصول.md").read_text(encoding="utf-8")
        assert there.get(f"/api/jobs/{second}/docs/0/files/searchable.pdf?download").status_code == 200
        names = zipfile.ZipFile(io.BytesIO(there.get(f"/api/jobs/{second}/results.zip").content)).namelist()
        assert "01-أصول/searchable.pdf" in names

        # The PDFs can be pointed to; other files are refused.
        url = f"/api/projects/{project['id']}/originals"
        wrong = tmp_path / "wrong"
        for path in ORDER:
            (wrong / path).parent.mkdir(parents=True, exist_ok=True)
            (wrong / path).write_bytes(encoded("PDF", 2))
        assert there.post(url, json={"input_dir": str(wrong)}).status_code == 400
        assert there.post(url, json={"input_dir": str(tmp_path / "not here")}).json()["missing"] == 0
        assert there.delete(f"/api/projects/{project['id']}").status_code == 204
        assert open_folder(there, usb).json()["reviewed"] == 2
        assert open_folder(there, tmp_path).status_code == 400


def test_copies_of_the_pdfs_make_the_folder_complete(client, library, tmp_path):  # noqa: F811
    Lines.gate = threading.Event()
    body = {"input_dir": str(library), "output_dir": str(tmp_path / "out"), "copy_pdfs": True}
    project_id = client.post("/api/projects", json=body).json()["id"]
    settled(client, project_id, lambda p: p["copied"] == 4)
    client.post(f"/api/projects/{project_id}/stop")
    Lines.gate.set()
    assert settled(client, project_id)["finished"] < 4
    assert client.delete(f"/api/projects/{project_id}").status_code == 204
    shutil.rmtree(library)
    with other_computer(tmp_path) as there:
        project = open_folder(there, tmp_path / "out").json()
        assert project["missing"] == 0 and project["status"] == "paused"
        there.post(f"/api/projects/{project_id}/resume")
        project = settled(there, project_id)
        assert project["finished"] == 4
        first = project["books"][0]["job"]
        there.post(f"/api/jobs/{first}/export", json={"page_breaks": True})
        assert wait(there, first)["status"] == "complete"


def test_only_one_computer_works_on_a_project(client, library, tmp_path):  # noqa: F811
    Lines.gate = threading.Event()
    output = tmp_path / "out"
    project_id = create(client, library, output)["id"]
    settled(client, project_id, lambda p: p["books"][1]["status"] == "running")
    here = client.app.state.projects
    with other_computer(tmp_path) as there:
        busy = open_folder(there, output)
        assert busy.status_code == 409 and busy.json()["host"]
        assert open_folder(there, output, force=True).status_code == 200
        here.check()
        assert client.get("/api/projects").json()[0]["status"] == "busy"
        assert client.get(f"/api/projects/{project_id}").status_code == 409
        first = there.get(f"/api/projects/{project_id}").json()["books"][0]["job"]
        there.patch(f"/api/jobs/{first}", json={"reviewed": True})
        before = {p: p.read_bytes() for p in (output / ".waraqa").rglob("job.json")}
        Lines.gate.set()
        time.sleep(0.5)  # the page being read here ends, without saving over the other computer's work
        assert {p: p.read_bytes() for p in before} == before
    here.check()  # closed there: it is free again, with what was done there
    project = client.get(f"/api/projects/{project_id}").json()
    assert project["books"][0]["reviewed"] and project["status"] == "paused"
    client.post(f"/api/projects/{project_id}/resume")
    assert settled(client, project_id)["finished"] == 4

    output.rename(tmp_path / "unplugged")
    here.check()
    assert client.get("/api/projects").json()[0]["status"] == "missing"
    assert client.get(f"/api/projects/{project_id}").status_code == 400
    assert open_folder(client, tmp_path / "unplugged").json()["output_dir"] == str(tmp_path / "unplugged")
    assert len(client.get("/api/projects").json()) == 1


def test_project_from_the_earlier_version_is_made_portable(client, library, tmp_path):  # noqa: F811
    output = tmp_path / "out"
    project = settled(client, create(client, library, output)["id"])
    # Put it back to how version 0.1.4 kept it.
    client.app.state.projects.close()
    data = tmp_path / "old"
    (data / "projects").mkdir(parents=True)
    shutil.copytree(output / ".waraqa" / "jobs", data / "jobs")
    for path in (data / "jobs").glob("*/job.json"):
        job = json.loads(path.read_text(encoding="utf-8"))
        job["docs"][0] |= {
            "files": [str(library / job["path"])],
            "folder": str((output / job["path"]).with_suffix("")),
        }
        job["output_dir"] = str((output / job["path"]).parent)
        del job["size"]
        path.write_text(json.dumps(job), encoding="utf-8")
    old = {k: project[k] for k in ("id", "name", "created", "input_dir", "output_dir")}
    old["jobs"] = [b["job"] for b in project["books"]]
    (data / "projects" / f"{project['id']}.json").write_text(json.dumps(old), encoding="utf-8")
    shutil.rmtree(output / ".waraqa")
    (output / "waraqa-project.json").unlink()

    with other_computer(tmp_path, "old") as c:
        before = c.get(f"/api/projects/{project['id']}").json()
        assert not before["portable"] and before["finished"] == 4 and before["missing"] == 0
        after = c.post(f"/api/projects/{project['id']}/portable").json()
        assert after["portable"] and after["books"] == before["books"]
        assert not list((data / "jobs").iterdir())
        first = after["books"][0]["job"]
        c.post(f"/api/jobs/{first}/export", json={"page_breaks": True})
        assert wait(c, first)["status"] == "complete"
        assert c.post(f"/api/projects/{project['id']}/copies").status_code == 200
        settled(c, project["id"], lambda p: p["copied"] == 4)
    with other_computer(tmp_path, "new") as c:
        assert open_folder(c, output).json()["finished"] == 4


def test_project_files_cannot_lead_out_of_their_folder(client, library, tmp_path):  # noqa: F811
    output = tmp_path / "out"
    project = settled(client, create(client, library, output)["id"])
    client.delete(f"/api/projects/{project['id']}")
    paths = [output / ".waraqa" / "jobs" / b["job"] / "job.json" for b in project["books"]]
    for path, change in zip(
        paths, ({"path": "../x.pdf"}, {"path": "/etc/x.pdf"}, {"docs": []}, {"settings": {"a": 1}})
    ):
        job = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps(job | change), encoding="utf-8")
    assert open_folder(client, output).status_code == 400
    file = output / "waraqa-project.json"
    saved = json.loads(file.read_text(encoding="utf-8"))
    file.write_text(json.dumps(saved | {"jobs": ["../../x"]}), encoding="utf-8")
    assert open_folder(client, output).status_code == 400
    file.write_text(json.dumps(saved | {"waraqa_project": 2}), encoding="utf-8")
    assert "newer" in open_folder(client, output).json()["detail"]
