"""Local web app: jobs, saved pages, pause/resume, exports and request checks, with small stand-in models."""

from __future__ import annotations

import io
import json
import threading
import time
import zipfile

import numpy as np
import pytest
from PIL import Image, ImageDraw

pytest.importorskip("starlette")
from starlette.testclient import TestClient

from waraqa import cli
from waraqa.book.analyze import Models
from waraqa.book.layout_detector import Region
from waraqa.ocr import Recognition
from waraqa.web import jobs
from waraqa.web.app import create_app

TEXT = "نص عربي"


class Lines:
    gate: threading.Event | None = None
    calls = 0

    def detect(self, _gray):
        Lines.calls += 1
        if Lines.gate is not None and Lines.calls > 1:
            assert Lines.gate.wait(10)
        return [(40.0, y, 360.0, y + 30) for y in (40.0, 100.0, 150.0)]


class Layout:
    threshold = 0.3

    def detect(self, _img):
        return [Region("picture", (40, 200, 360, 300), 0.9)]


class Reader:
    def recognize(self, images, crop=True, split=True):
        return [Recognition(TEXT, TEXT[::-1], 0.9) for _ in images]


class Couplets:
    def pairs(self, *_args):
        return []


@pytest.fixture
def client(tmp_path, monkeypatch):
    Lines.gate, Lines.calls = None, 0
    monkeypatch.setattr(jobs, "_find_model", lambda *_a, **_kw: None)
    monkeypatch.setattr(jobs, "_download_model", lambda name, *_a, **_kw: name)
    monkeypatch.setattr(jobs, "hub_config", lambda: {})
    monkeypatch.setattr(jobs, "load_models_from_paths", lambda _p: Models(Reader(), Lines(), Layout(), Couplets()))
    monkeypatch.setattr(jobs, "Waraqa", lambda *_a, **_kw: Reader())
    with TestClient(create_app(jobs.JobStore(tmp_path)), base_url="http://127.0.0.1") as c:
        yield c


def page_image() -> Image.Image:
    image = Image.new("RGB", (400, 500), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((40, 45, 360, 60), fill="black")
    draw.rectangle((40, 105, 360, 120), fill="black")
    draw.rectangle((40, 155, 360, 170), fill="black")
    draw.rectangle((40, 200, 360, 300), fill="red")
    return image


def encoded(kind: str, pages: int = 1) -> bytes:
    buffer = io.BytesIO()
    extra = {"save_all": True, "append_images": [page_image()] * (pages - 1)} if kind == "PDF" else {}
    page_image().save(buffer, kind, **extra)
    return buffer.getvalue()


def post(client, files, **settings):
    return client.post("/api/jobs", files=[("files", f) for f in files], data={"settings_json": json.dumps(settings)})


def wait(client, job_id, test=lambda j: j["status"] not in ("queued", "running")):
    for _ in range(400):
        job = client.get(f"/api/jobs/{job_id}").json()
        if test(job):
            return job
        time.sleep(0.05)
    raise AssertionError(job)


def test_pdf_job_exports_pages_and_zip(client):
    created = post(client, [("../كتاب.pdf", encoded("PDF", 3))], pages="1,3", title="عنوان")
    assert created.status_code == 201, created.text
    job = wait(client, created.json()["id"])
    assert job["status"] == "complete", job
    doc = job["docs"][0]
    assert doc["name"] == "عنوان"
    assert [p["number"] for p in doc["pages"]] == [1, 3]
    assert [f["name"] for f in doc["files"]] == list(jobs.OUTPUT_ORDER)

    base = f"/api/jobs/{job['id']}/docs/0"
    page = client.get(f"{base}/pages/p0001.json").json()
    assert page["lines"][0]["text"] == TEXT
    assert client.get(f"{base}/pages/p0001.jpg").headers["content-type"] == "image/jpeg"
    assert TEXT in client.get(f"{base}/pages/p0001.md").text
    html = client.get(f"{base}/pages/p0001.html")
    assert "sandbox" in html.headers["content-security-policy"]
    crop = page["assets"][0]["file"]
    assert f"assets/{crop}" in html.text
    assert client.get(f"{base}/pages/assets/{crop}").status_code == 200
    assert client.get(f"{base}/files/assets/{crop}").status_code == 200
    assert "attachment" in client.get(f"{base}/files/book.epub?download").headers["content-disposition"]
    names = zipfile.ZipFile(io.BytesIO(client.get(f"/api/jobs/{job['id']}/results.zip").content)).namelist()
    assert "01-عنوان/book.docx" in names and f"01-عنوان/assets/{crop}" in names

    assert client.delete(f"/api/jobs/{job['id']}").status_code == 204
    assert client.get(f"/api/jobs/{job['id']}").status_code == 404


def test_pause_keeps_finished_pages_and_resume_reads_only_the_rest(client):
    Lines.gate = threading.Event()
    job_id = post(client, [("book.pdf", encoded("PDF", 3))]).json()["id"]
    wait(client, job_id, lambda j: j["completed_pages"] == 1)
    client.post(f"/api/jobs/{job_id}/stop")
    assert client.delete(f"/api/jobs/{job_id}").status_code == 400
    Lines.gate.set()
    job = wait(client, job_id)
    assert (job["status"], job["completed_pages"], job["total_pages"]) == ("paused", 2, 3)
    assert job["docs"][0]["files"], "finished pages are exported on pause"

    client.post(f"/api/jobs/{job_id}/resume")
    job = wait(client, job_id)
    assert (job["status"], job["completed_pages"]) == ("complete", 3)
    assert Lines.calls == 3
    assert client.get(f"/api/jobs/{job_id}/docs/0/files/book.jsonl").text.count("\n") == 3


def test_combine_and_document_errors(client):
    images = [("a.png", encoded("PNG")), ("a.png", encoded("PNG"))]
    job = wait(client, post(client, images, combine=True).json()["id"])
    assert job["status"] == "complete" and len(job["docs"]) == 1 and job["total_pages"] == 2
    job = wait(client, post(client, [("bad.pdf", b"nope"), images[0]]).json()["id"])
    assert job["status"] == "completed_with_errors"
    assert [d["status"] for d in job["docs"]] == ["failed", "complete"]
    assert "bad.pdf" in job["docs"][0]["error"]


def test_line_mode(client):
    line = io.BytesIO()
    Image.fromarray(np.full((40, 300), 255, np.uint8)).save(line, "PNG")
    job = wait(client, post(client, [("line.png", line.getvalue())], mode="lines").json()["id"])
    assert job["status"] == "complete"
    base = f"/api/jobs/{job['id']}/docs/0"
    assert client.get(f"{base}/pages/p0001.json").json() == {"file": "line.png", "text": TEXT, "confidence": 0.9}
    assert client.get(f"{base}/files/lines.txt").text == TEXT + "\n"
    assert client.get(f"{base}/pages/p0001.md").status_code == 404
    assert post(client, [("book.pdf", encoded("PDF"))], mode="lines").status_code == 400


def test_model_failure_is_reported_and_resumable(client, monkeypatch):
    working = jobs.load_models_from_paths

    def fail(_paths):
        raise OSError("offline")

    monkeypatch.setattr(jobs, "load_models_from_paths", fail)
    job_id = post(client, [("a.png", encoded("PNG"))]).json()["id"]
    job = wait(client, job_id)
    assert job["status"] == "failed" and "offline" in job["message"] and "models folder" in job["message"]
    monkeypatch.setattr(jobs, "load_models_from_paths", working)
    client.post(f"/api/jobs/{job_id}/resume")
    assert wait(client, job_id)["status"] == "complete"


@pytest.mark.parametrize(
    "settings",
    [
        {"pages": "5-1"},
        {"pages": "1-999999999"},
        {"workers": 0},
        {"workers": True},
        {"mode": "x"},
        {"version": "../v1"},
        {"page_separator": "{page:>99999999}"},
        {"layout_threshold": "0.3"},
        {"nope": 1},
    ],
)
def test_bad_settings_are_refused(client, settings):
    response = post(client, [("a.png", encoded("PNG"))], **settings)
    assert response.status_code == 400 and response.json()["detail"]
    assert client.get("/api/jobs").json() == []


def test_requests_from_other_sites_and_paths_outside_results_are_refused(client):
    assert client.get("/", headers={"host": "evil.example"}).status_code == 400
    refused = client.post("/api/jobs", headers={"sec-fetch-site": "cross-site"})
    assert refused.status_code == 403
    job = wait(client, post(client, [("a.png", encoded("PNG"))]).json()["id"])
    base = f"/api/jobs/{job['id']}/docs"
    for path in (
        "0/files/..%2f..%2fjob.json",
        "0/files/nope",
        "9/files/book.md",
        "0/pages/p1.json",
        "0/files/assets/..",
    ):
        assert client.get(f"{base}/{path}").status_code == 404
    assert client.post("/api/jobs", files=[("files", ("x.exe", b"x"))]).status_code == 400
    assert client.post("/api/jobs").status_code == 400


def test_interrupted_job_can_be_resumed_after_restart(tmp_path):
    job_id = "a" * 32
    folder = tmp_path / "jobs" / job_id
    folder.mkdir(parents=True)
    docs = [{"name": "b", "files": [], "status": "running", "error": "", "pages": [], "done": []}]
    saved = {"id": job_id, "created": 1, "status": "running", "message": "", "settings": {"mode": "book"}, "docs": docs}
    (folder / "job.json").write_text(json.dumps(saved))
    job = jobs.JobStore(tmp_path).snapshot(job_id)
    assert (job["status"], job["message"], job["docs"][0]["status"]) == ("paused", "interrupted", "paused")


def test_page_and_static_files_are_served(client):
    assert "static/app.js" in client.get("/").text
    for name in ("app.js", "i18n.js", "app.css", "icon.svg"):
        assert client.get(f"/static/{name}").status_code == 200
    assert client.get("/api/config").json()["versions"][0]
    assert {f["name"] for f in client.get("/api/models?mode=lines").json()["files"]} == {"reader", "lines"}


def test_headings_can_be_left_out_without_reading_again(client, monkeypatch):
    monkeypatch.setattr(
        Layout,
        "detect",
        lambda *_a: [Region("section_header", (0, 30, 400, 80), 0.9), Region("text", (0, 90, 400, 190), 0.9)],
    )
    monkeypatch.setattr(
        Reader,
        "recognize",
        lambda _s, images, **_kw: [Recognition(t, t, 0.9) for t in ("عنوان", "أول", "ثان")][: len(images)],
    )
    job_id = post(client, [("a.pdf", encoded("PDF"))]).json()["id"]
    assert wait(client, job_id)["status"] == "complete"
    base = f"/api/jobs/{job_id}/docs/0"
    outputs = ("book.md", "book.html", "book.txt", "book.jsonl")
    assert all("عنوان" in client.get(f"{base}/files/{name}").text for name in outputs)
    calls = Lines.calls

    assert client.post(f"/api/jobs/{job_id}/export", json={"exclude_headings": True}).status_code == 200
    assert wait(client, job_id)["status"] == "complete"
    for name in outputs:
        text = client.get(f"{base}/files/{name}").text
        assert "عنوان" not in text and "أول" in text
    assert "عنوان" not in client.get(f"{base}/pages/p0001.md").text
    assert client.get(f"{base}/pages/p0001.json").json()["lines"][0]["role"] == "heading"

    client.post(f"/api/jobs/{job_id}/export", json={"exclude_headings": False})
    wait(client, job_id)
    assert "عنوان" in client.get(f"{base}/files/book.md").text
    assert Lines.calls == calls
    assert client.post(f"/api/jobs/{job_id}/export", json={"pages": "1"}).status_code == 400


def test_line_roles_can_be_corrected(client, monkeypatch):
    regions = [Region("section_header", (0, 30, 400, 80), 0.9), Region("text", (0, 90, 400, 190), 0.9)]
    read = [Recognition(t, t, 0.9) for t in ("عنوان", "أول", "ثان")]
    monkeypatch.setattr(Layout, "detect", lambda *_a: regions)
    monkeypatch.setattr(Reader, "recognize", lambda _s, images, **_kw: read[: len(images)])
    job_id = post(client, [("a.pdf", encoded("PDF"))], exclude_headings=True).json()["id"]
    assert wait(client, job_id)["status"] == "complete"
    base, calls = f"/api/jobs/{job_id}/docs/0", Lines.calls

    def change(**roles):
        return client.patch(f"{base}/pages/p0001/roles", json={k[1:]: v for k, v in roles.items()}).status_code

    def export():
        client.post(f"/api/jobs/{job_id}/export", json={})
        assert not wait(client, job_id)["docs"][0]["edited"]
        return client.get(f"{base}/files/book.md").text

    assert "عنوان" not in client.get(f"{base}/files/book.md").text
    assert change(_0="body", _1="footnote") == 204
    page = client.get(f"{base}/pages/p0001.json").json()
    assert [x["role"] for x in page["lines"]] == ["body", "footnote", "body"]
    assert page["detected"] == {"0": "heading", "1": "body"}
    assert page["order"] == [0, 2, 1]  # footnotes are read after the text
    assert "عنوان" in client.get(f"{base}/pages/p0001.md").text
    assert client.get(f"/api/jobs/{job_id}").json()["docs"][0]["edited"]
    text = export()
    assert text.index("عنوان") < text.index("ثان") < text.index("أول") and "# عنوان" not in text
    assert change(_0="body", _1=None) == 204
    assert "عنوان\n\nأول ثان" in export()  # still apart from the paragraph below it

    assert change(_0=None, _1=None) == 204
    assert client.get(f"{base}/pages/p0001.json").json()["detected"] == {}
    assert "عنوان" not in export()
    assert change(_9="body") == change(_0="table") == change(_0=["body"]) == change() == 400
    assert client.patch(f"{base}/pages/p0002/roles", json={"0": "body"}).status_code == 404
    assert Lines.calls == calls


def test_corrected_role_outlives_the_whole_book_rules(client, monkeypatch):
    """A short line repeated at the top of three pages is a running header, unless the user says otherwise."""
    read = [Recognition(t, t, 0.9) for t in ("باب المياه", "أول", "ثان")]
    monkeypatch.setattr(Layout, "detect", lambda *_a: [Region("page_header", (0, 30, 400, 80), 0.9)])
    monkeypatch.setattr(Lines, "detect", lambda *_a: [(120.0, y, 280.0, y + 30) for y in (40.0, 100.0, 150.0)])
    monkeypatch.setattr(Reader, "recognize", lambda _s, images, **_kw: read[: len(images)])
    job_id = post(client, [("a.pdf", encoded("PDF", 3))]).json()["id"]
    assert wait(client, job_id)["status"] == "complete"
    base = f"/api/jobs/{job_id}/docs/0"
    assert client.get(f"{base}/pages/p0002.json").json()["lines"][0]["role"] == "header"
    assert "باب المياه" not in client.get(f"{base}/files/book.txt").text
    assert client.patch(f"{base}/pages/p0002/roles", json={"0": "body"}).status_code == 204
    client.post(f"/api/jobs/{job_id}/export", json={})
    wait(client, job_id)
    for name in ("book.txt", "book.md", "book.html"):
        assert client.get(f"{base}/files/{name}").text.count("باب المياه") == 1


def test_exports_are_copied_to_the_output_folder(client, tmp_path):
    chosen = tmp_path / "نتائج"
    assert client.put("/api/folders", json={"output_dir": str(chosen)}).json()["output_dir"] == str(chosen)
    (chosen / "a").mkdir()  # someone else's folder of the same name is left alone
    job = wait(client, post(client, [("a.png", encoded("PNG"))]).json()["id"])
    folder = chosen / "a (2)"
    assert job["docs"][0]["folder"] == str(folder)
    assert {p.name for p in folder.iterdir()} == {"a.epub", "a.docx", "a.md", "a.html", "a.txt", "a.jsonl", "assets"}
    client.post(f"/api/jobs/{job['id']}/export", json={"page_breaks": True})
    assert wait(client, job["id"])["docs"][0]["folder"] == str(folder)
    assert not list((chosen / "a").iterdir()) and len(list(chosen.iterdir())) == 2


def test_folder_choice_is_checked_and_remembered(client, tmp_path):
    for bad in ({"model_dir": str(tmp_path / "none")}, {"output_dir": "relative"}, {"other": "x"}, {"model_dir": 1}):
        assert client.put("/api/folders", json=bad).status_code == 400
    client.put("/api/folders", json={"model_dir": str(tmp_path)})
    assert jobs.JobStore(tmp_path).options.model_dir == tmp_path
    client.put("/api/folders", json={"model_dir": ""})
    assert jobs.JobStore(tmp_path).options.model_dir is None
    client.app.state.folders_editable = False
    assert client.put("/api/folders", json={"model_dir": ""}).status_code == 403


@pytest.mark.parametrize("flat", [False, True])
def test_models_are_found_in_the_chosen_folder(tmp_path, flat):
    names = jobs.model_names(jobs.Settings(version="v1"))
    for name in names.values():
        path = tmp_path / (name.split("/")[-1] if flat else name)
        path.parent.mkdir(exist_ok=True)
        path.touch()
    found = jobs.model_files(jobs.Settings(version="v1"), jobs.ModelOptions(model_dir=tmp_path))
    assert found.keys() == names.keys() and all(str(p).startswith(str(tmp_path)) for p in found.values())


def test_cli_web_command(monkeypatch):
    seen = []
    monkeypatch.setattr("waraqa.web.app.main", lambda argv: seen.append(argv) or 0)
    assert cli.main(["web", "--port", "9000"]) == 0
    assert seen == [["--port", "9000"]]
