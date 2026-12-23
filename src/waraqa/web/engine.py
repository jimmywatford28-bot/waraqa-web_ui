"""Resumable page-by-page conversion on top of the book pipeline.

``waraqa.book.convert`` converts a whole book in one call. The web interface also has to show pages as they finish
and to stop and continue, so each analyzed page is saved here before ``build_outputs`` assembles the exports.
"""

from __future__ import annotations

import concurrent.futures
import importlib
import json
import multiprocessing
import os
import shutil
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image

from ..book._paths import _file_sha256
from ..book.analyze import Models, analyze_page
from ..book.book_rules import fix_book
from ..book.convert import ModelPaths
from ..book.export import blocks, heading_levels, markdown
from ..book.geometry import contains_center
from ..book.page import Page
from ..book.render import BookRenderer, html_document
from ..book.roles import Role
from ..book.rules import order_page
from ..book.source import iter_pages
from ..book.toc import table_of_contents

book = importlib.import_module("waraqa.book.convert")  # the package attribute of this name is the function
PREVIEW_SIDE = 1800


@dataclass(frozen=True)
class PageTask:
    """One page still to be read; plain values only, so it can be sent to a worker process."""

    page_id: str
    path: str
    number: int | None  # 1-based PDF page, None for an image
    sha256: str | None
    work: str


def plan(paths: Sequence[Path], pages: Sequence[int] | None, work: Path) -> list[PageTask]:
    """List every page of a document made of one or more PDFs and images."""
    found: list[tuple[Path, int | None, str | None]] = []
    for path in paths:
        if path.suffix.lower() != ".pdf":
            found.append((path, None, None))
            continue
        try:
            pdf = pdfium.PdfDocument(path)
        except pdfium.PdfiumError as exc:
            raise ValueError(f"{path.name} could not be opened as a PDF (damaged or password-protected)") from exc
        try:
            count = len(pdf)
        finally:
            pdf.close()
        numbers = list(range(1, count + 1)) if pages is None else list(pages)
        for number in numbers:
            if not 1 <= number <= count:
                raise ValueError(f"{path.name} has {count} pages, no page {number}")
        digest = _file_sha256(path)
        found.extend((path, number, digest) for number in numbers)
    return [
        PageTask(book._page_id(k, len(found)), str(path.resolve()), number, digest, str(work))
        for k, (path, number, digest) in enumerate(found)
    ]


def checkpoint(work: Path, page_id: str) -> Path:
    return work / "pages" / f"{page_id}.json"


def save_preview(image: Image.Image, path: Path) -> None:
    preview = image.convert("RGB")
    preview.thumbnail((PREVIEW_SIDE, PREVIEW_SIDE))
    preview.save(path, quality=82)


def run_page(models: Models, task: PageTask) -> str:
    """Read one page and save its picture, crops and record. The record is written last and marks it as done."""
    work, path = Path(task.work), Path(task.path)
    for name in ("pages", "previews", "assets"):
        (work / name).mkdir(parents=True, exist_ok=True)
    pdf = task.number is not None
    # Uploads never change, so the stored PDF is its own snapshot and is not copied again for every page.
    item = next(
        iter_pages(
            path,
            [task.number] if task.number is not None else None,
            _snapshot_path=path if pdf else None,
            _pdf_sha256=task.sha256,
            _canonical_pdf=task.path if pdf else None,
            _display_stem=path.stem,
        )
    )
    result = analyze_page(models, task.page_id, item.image, item.source)
    result.page.source_name = item.name
    result.page.image_path = item.image_path if item.source is None else None
    for name, crop in result.crops.items():
        crop.save(work / "assets" / name)
    image = item.image
    if result.page.rotation:
        image = image.rotate(result.page.rotation, expand=True)
    save_preview(image, work / "previews" / f"{task.page_id}.jpg")
    target = checkpoint(work, task.page_id)
    partial = target.with_suffix(".tmp")
    partial.write_text(json.dumps(result.page.to_dict(), ensure_ascii=False), encoding="utf-8")
    os.replace(partial, target)
    return task.page_id


def set_layout_threshold(models: Models, threshold: float) -> Models:
    models.layout.threshold = threshold
    return models


def _init_worker(paths: ModelPaths, threshold: float) -> None:
    book._worker_init(paths)
    assert book._WORKER_MODELS is not None
    set_layout_threshold(book._WORKER_MODELS, threshold)


def _run_in_worker(task: PageTask) -> str:
    assert book._WORKER_MODELS is not None
    return run_page(book._WORKER_MODELS, task)


def run_pages(
    tasks: Sequence[PageTask],
    models: Models,
    *,
    done: Callable[[str], None],
    stopping: Callable[[], bool],
) -> None:
    for task in tasks:
        if stopping():
            return
        done(run_page(models, task))


def run_pages_parallel(
    tasks: Sequence[PageTask],
    paths: ModelPaths,
    threshold: float,
    workers: int,
    *,
    done: Callable[[str], None],
    stopping: Callable[[], bool],
) -> None:
    """Like ``run_pages`` in several processes. Pages already being read finish when a stop is requested."""
    # "spawn": forking a server that has threads and ONNX sessions can deadlock the children.
    context = multiprocessing.get_context("spawn")
    with concurrent.futures.ProcessPoolExecutor(
        max_workers=min(workers, len(tasks)), mp_context=context, initializer=_init_worker, initargs=(paths, threshold)
    ) as pool:
        waiting = iter(tasks)
        running: set[concurrent.futures.Future[str]] = set()
        while True:
            while len(running) < workers and not stopping() and (task := next(waiting, None)) is not None:
                running.add(pool.submit(_run_in_worker, task))
            if not running:
                return
            finished, running = concurrent.futures.wait(running, return_when=concurrent.futures.FIRST_COMPLETED)
            for future in finished:
                done(future.result())


def load_page(path: Path) -> Page:
    return Page.from_dict(json.loads(path.read_text(encoding="utf-8")))


def fixed_lines(page: Page) -> set[int]:
    """Lines printed inside a picture or table. Exports show those as a whole, so the role of a line has no effect."""
    boxes = [a.box for a in page.assets if a.label in ("table", "picture") and not a.text]
    return {i for i, line in enumerate(page.lines) if any(contains_center(box, line.box) for box in boxes)}


def set_roles(page: Page, roles: Mapping[int, Role]) -> Page:
    """Give lines the roles chosen by the user, and put the page in the reading order that follows from them."""
    if not roles:
        return page
    # The text after a heading is a paragraph of its own, and stays one when the heading turns out to be body text.
    for i, following in zip(page.order, page.order[1:]):
        if i in roles and page.lines[i].role == Role.HEADING and page.lines[following].role != Role.HEADING:
            page.lines[following].start = True
    for i, role in roles.items():
        page.lines[i].role = role
        for asset in page.assets:
            asset.caption_lines = [k for k in asset.caption_lines if k != i]
    page.pairs = [pair for pair in page.pairs if not roles.keys() & set(pair)]
    page.entries = [entry for entry in page.entries if not roles.keys() & set(entry)]
    page.order = order_page(
        [line.box for line in page.lines],
        [line.text for line in page.lines],
        page.width,
        page.height,
        [line.role for line in page.lines],
        page.pairs,
        page.entries,
        asset_boxes={
            Role.TABLE: [a.box for a in page.assets if a.label == "table"],
            Role.FIGURE_TEXT: [a.box for a in page.assets if a.label == "picture"],
        },
    )
    return page


def leave_out(page: Page, roles: Collection[Role]) -> Page:
    """Drop the text of lines with these roles from everything made from ``page``; the lines keep their places."""
    for line in page.lines:
        if line.role in roles:
            line.role, line.text, line.visual = Role.OTHER, "", ""
    return page


def assemble(
    work: Path,
    out: Path,
    page_ids: Sequence[str],
    title: str,
    *,
    page_breaks: bool,
    separator: str,
    exclude: Collection[Role] = (),
    roles: Mapping[str, Mapping[int, Role]] | None = None,
    pdf: str | None = None,
    searchable: bool = True,
) -> None:
    """Build every export from the saved pages, replacing earlier (partial) exports only on success.

    ``pdf``: where the one PDF of the document is now, when it can have moved since the pages were read. Without it
    (``searchable=False``) the searchable PDF is left as it was; everything else needs the saved pages only.
    """
    pages = [load_page(checkpoint(work, page_id)) for page_id in page_ids]
    if pdf is not None:
        for page in pages:
            if page.source is not None:
                page.source = replace(page.source, pdf=pdf)
    # Whole-book corrections decide what is a header or heading, so they come before the roles chosen by the user and
    # before leaving anything out. The pages are kept as they are in between: the page view shows what was left out,
    # and a chosen role can be taken back.
    fix_book(pages)
    final = work / "final"
    final.mkdir(exist_ok=True)
    for page_id, page in zip(page_ids, pages):
        (final / f"{page.name}.json").write_text(json.dumps(page.to_dict(), ensure_ascii=False), encoding="utf-8")
        leave_out(set_roles(page, (roles or {}).get(page_id, {})), exclude)
    fresh = out.with_name(out.name + ".new")
    shutil.rmtree(fresh, ignore_errors=True)
    if (work / "assets").is_dir():
        shutil.copytree(work / "assets", fresh / "assets")
    fresh.mkdir(parents=True, exist_ok=True)
    book.build_outputs(
        pages,
        fresh,
        title,
        page_breaks=page_breaks,
        page_separator=separator,
        _roles_final=True,
        _searchable=searchable,
    )
    if not searchable and (out / "searchable.pdf").is_file():
        shutil.copyfile(out / "searchable.pdf", fresh / "searchable.pdf")
    if not any((fresh / "assets").glob("*")):
        shutil.rmtree(fresh / "assets", ignore_errors=True)
    shutil.rmtree(out, ignore_errors=True)
    os.replace(fresh, out)


def page_html(page: Page) -> str:
    return html_document(page.name, "".join(BookRenderer().render([page])))


def page_markdown(page: Page) -> str:
    renderer = BookRenderer()
    chunks = renderer.render([page])
    return markdown(blocks(chunks), heading_levels(table_of_contents(renderer.headings, len(chunks))))
