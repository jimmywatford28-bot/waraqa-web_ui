"""Read a real scan with a built backend: python desktop/smoke_backend.py <backend program> <models folder>."""

import json
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from urllib.request import ProxyHandler, Request, build_opener

from PIL import Image

PORT = 7999
BASE = f"http://127.0.0.1:{PORT}"
open_url = build_opener(ProxyHandler({})).open


def call(path, data=None, kind="application/json", method=None):
    request = Request(BASE + path, data=data, headers={"Content-Type": kind}, method=method)
    with open_url(request, timeout=60) as response:
        return json.loads(response.read())


def wait(job_id):
    for _ in range(600):
        job = call(f"/api/jobs/{job_id}")
        if job["status"] not in ("queued", "running"):
            return job
        time.sleep(0.5)
    raise SystemExit(f"the job did not finish: {ascii(job)}")


def post_images(content, settings):
    mark = uuid.uuid4().hex
    parts = [
        f'--{mark}\r\nContent-Disposition: form-data; name="settings_json"\r\n\r\n{json.dumps(settings)}\r\n'.encode()
    ]
    for name in ("one.png", "two.png"):
        head = f'--{mark}\r\nContent-Disposition: form-data; name="files"; filename="{name}"\r\n'
        parts += [f"{head}Content-Type: image/png\r\n\r\n".encode(), content, b"\r\n"]
    parts.append(f"--{mark}--\r\n".encode())
    return call("/api/jobs", b"".join(parts), f"multipart/form-data; boundary={mark}")


def main(backend, models, offline=""):
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        scan = Path(folder) / "scan.png"
        page = Image.open(Path(__file__).parents[1] / "assets" / "example.png").convert("RGB").crop((40, 70, 570, 405))
        page.resize((page.width * 3, page.height * 3), Image.Resampling.LANCZOS).save(scan)
        args = ["--port", str(PORT), "--data", str(Path(folder) / "data"), "--model-dir", models, "--exit-with-parent"]
        server = subprocess.Popen([backend, *args], stdin=subprocess.PIPE)
        try:
            for _ in range(300):
                try:
                    call("/api/config")
                    break
                except OSError:
                    if server.poll() is not None:
                        raise SystemExit(f"the backend stopped with code {server.returncode}") from None
                    time.sleep(0.4)
            models_ready = call("/api/models")
            assert models_ready["ready"], models_ready
            for workers in (1, 2):
                started = time.time()
                job = wait(post_images(scan.read_bytes(), {"workers": workers, "combine": True})["id"])
                assert job["status"] == "complete", job
                with open_url(f"{BASE}/api/jobs/{job['id']}/docs/0/files/book.txt") as response:
                    text = response.read().decode()
                print(f"workers={workers}: {time.time() - started:.1f} s\n{ascii(text[:160])}")
                assert text.count("الطريقة") >= 4, ascii(text)
            # A folder with subfolders, as a project.
            library, results = Path(folder) / "library", Path(folder) / "results"
            for name in ("one.pdf", "كتب/two.pdf"):
                (library / name).parent.mkdir(parents=True, exist_ok=True)
                Image.open(scan).save(library / name)
            body = json.dumps({"input_dir": str(library), "output_dir": str(results)}).encode()
            project = call("/api/projects", body)
            for _ in range(600):
                project = call(f"/api/projects/{project['id']}")
                if project["status"] not in ("queued", "running"):
                    break
                time.sleep(0.5)
            assert project["status"] == "complete", ascii(project)
            for name in ("one/one", "كتب/two/two"):
                assert (results / f"{name}.txt").read_text(encoding="utf-8").count("الطريقة") >= 2, ascii(name)
                assert (results / f"{name}-searchable.pdf").is_file(), ascii(name)
            # Opened from its folder alone, as on another computer: moved, and without the PDFs.
            call(f"/api/projects/{project['id']}/stop", b"")
            open_url(Request(f"{BASE}/api/projects/{project['id']}", method="DELETE"), timeout=60).close()
            moved = results.rename(Path(folder) / "moved")
            library.rename(Path(folder) / "gone")
            project = call("/api/projects/open", json.dumps({"output_dir": str(moved)}).encode())
            assert (project["finished"], project["missing"]) == (2, 2), ascii(project)
            book = project["books"][0]["job"]
            call(f"/api/jobs/{book}/export", b'{"page_breaks": true}')
            assert wait(book)["status"] == "complete"
            print("project: the results have the folders of the input")
            if offline == "--offline":
                print("backend smoke test passed, without the download")
                return
            # Downloading still has to work, for people who choose an empty models folder.
            empty = Path(folder) / "models"
            empty.mkdir()
            call("/api/folders", json.dumps({"model_dir": str(empty)}).encode(), method="PUT")
            job = wait(post_images(scan.read_bytes(), {"mode": "lines", "version": "v1-int8"})["id"])
            assert job["status"] == "complete", job
            assert len(list(empty.rglob("*.onnx"))) == 2, list(empty.rglob("*"))
        finally:
            server.stdin.close()
            server.wait(timeout=30)
        print("backend smoke test passed")


if __name__ == "__main__":
    main(*sys.argv[1:])
